import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from starlette.responses import StreamingResponse

from app.common.response import Response
from app.database import get_db
from app.dependencies.auth import get_current_user
from app.models.chat import Conversation, Message, PendingAction
from app.schemas.ai import StreamRequest, RenameRequest
from app.schemas.reservation import ReservationCreateRequest
from app.services import agent_service, chat_service as chat, reservation_service

router = APIRouter(prefix="/ai", tags=["AI相关的接口"])
auth = Depends(get_current_user)
database = Depends(get_db)


@router.get("/conversations")
def conversations(page: int = Query(1, ge=1), user=auth, db=database):
    rows = db.query(Conversation).filter_by(user_id=user.id, is_deleted=False).order_by(
        Conversation.last_message_time.desc(), Conversation.id.desc()
    ).offset((page - 1) * 30).limit(30).all()
    return Response.success(data=[dict(id=c.id, title=c.title, time=c.last_message_time) for c in rows])


@router.get("/conversations/{cid}/messages")
def messages(cid: int, before_id: int | None = None, user=auth, db=database):
    row = chat.owned(db, user.id, cid)
    return Response.success(data=dict(title=row.title, messages=chat.messages(db, cid, before_id)))


@router.patch("/conversations/{cid}")
def rename(cid: int, data: RenameRequest, user=auth, db=database):
    chat.owned(db, user.id, cid, lock=True).title = data.title
    db.commit()
    return Response.success()


@router.delete("/conversations/{cid}")
def delete(cid: int, user=auth, db=database):
    chat.owned(db, user.id, cid, lock=True).is_deleted = True
    db.commit()
    return Response.success()


@router.post("/actions/{aid}/{operation}")
def action(aid: int, operation: str, user=auth, db=database):
    parent = db.query(Message).join(PendingAction).filter(
        PendingAction.id == aid, Message.user_id == user.id).first()
    if not parent or operation not in ("confirm", "cancel"):
        raise HTTPException(404, "预约方案不存在")
    chat.owned(db, user.id, parent.conversation_id, lock=True)
    row = db.query(PendingAction).filter_by(id=aid).with_for_update().one()
    if chat.status(row) == "pending":
        if operation == "confirm":
            row.result_id = reservation_service.create_reservation(
                db, user, ReservationCreateRequest(**row.params), commit=False)
            row.status = "completed"
        else:
            row.status = "cancelled"
    result = dict(status=chat.status(row), result_id=row.result_id)
    db.commit()
    return Response.success(data=result)


def sse(event):
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.post("/chat/stream")
def stream_chat(data: StreamRequest, user=auth, db=database):
    # 结束鉴权读取事务，避免在 MySQL REPEATABLE READ 下读取旧的会话快照。
    db.expunge(user)
    db.rollback()
    meta, history = chat.begin(db, user, data)
    db.commit()

    async def event_gen():
        if meta.get("replay"):
            yield sse(dict(type="conversation", **meta))
            yield sse({"type": "reload"})
            return
        parts, steps, proposals = [], [], []
        state = "interrupted"
        error = "回答中断，请核对历史记录"
        try:
            yield sse(dict(type="conversation", **meta))
            async with asyncio.timeout(150):
                async for event in agent_service.stream_agent(user, history, proposals):
                    kind = event["type"]
                    if kind == "token":
                        parts.append(event["content"])
                    elif kind == "tool_end":
                        # 旧工具步骤为字符串。选时步骤额外保存绝对日期和资源，跨天恢复也不会漂移。
                        if event.get("booking"):
                            steps.append(dict(label=event["label"], booking=event["booking"]))
                        else:
                            steps.append(event["label"])
                    elif kind == "error":
                        error, state = event["message"], "failed"
                        break
                    elif kind == "done":
                        state = "completed" if "".join(parts).strip() or proposals else "failed"
                        if state == "failed":
                            error = "模型未返回有效回答，请稍后重试。"
                        break
                    yield sse(event)
        except TimeoutError:
            error, state = "请求超时，请稍后重试。", "failed"
        except Exception:
            logging.exception("AI stream failed message_id=%s", meta["message_id"])
            state = "failed"
        finally:
            content = "".join(parts)
            if state == "failed":
                content = (content + "\n\n" + error).strip()
            saved = chat.finish(meta, content, steps, state, proposals)
        if saved and state == "completed":
            yield sse(dict(type="done", **meta))
        else:
            yield sse(dict(type="error", message=error))

    return StreamingResponse(event_gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no"
    })
