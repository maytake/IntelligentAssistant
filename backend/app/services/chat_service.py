from datetime import datetime, timedelta

from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage

from app.database import SessionLocal
from app.models.chat import Conversation, Message, PendingAction
from app.models.user import User


def owned(db, uid, cid, lock=False):
    query = db.query(Conversation).filter_by(id=cid, user_id=uid, is_deleted=False)
    chat = (query.with_for_update() if lock else query).first()
    if not chat:
        raise HTTPException(404, "会话不存在")
    return chat


def status(row):
    if isinstance(row, PendingAction):
        if row.status == "pending" and row.expire_time <= datetime.now():
            return "expired"
    elif row.status == "streaming" and row.create_time < datetime.now() - timedelta(minutes=3):
        return "interrupted"
    return row.status


def messages(db, cid, before=None, limit=30):
    query = db.query(Message, PendingAction).outerjoin(
        PendingAction, PendingAction.message_id == Message.id
    ).filter(Message.conversation_id == cid)
    if before:
        query = query.filter(Message.id < before)
    rows = query.order_by(Message.id.desc()).limit(limit).all()
    return [dict(id=m.id, role=m.role, content=m.content, status=status(m),
                 request_id=m.request_id,
                 steps=[step["label"] if isinstance(step, dict) else step for step in m.tool_steps],
                 booking=next((step["booking"] for step in m.tool_steps
                               if isinstance(step, dict) and "booking" in step), None),
                 action=dict(id=a.id, status=status(a), result_id=a.result_id, **a.params) if a else None)
            for m, a in reversed(rows)]


def history(db, cid):
    rows = messages(db, cid, limit=80)
    turns = []
    for user, answer in zip(rows, rows[1:]):
        if (user["role"] != "user" or answer["role"] != "assistant"
                or user["request_id"] != answer["request_id"] or answer["status"] != "completed"):
            continue
        text = answer["content"]
        if a := answer["action"]:
            text += f"\n[预约卡片状态 {a['status']}，提交编号 {a['result_id']}]"
        reply = AIMessage(content=text, response_metadata={"booking": answer["booking"]})
        turns.append([HumanMessage(content=user["content"]), reply])
    return [msg for pair in turns[-10:] for msg in pair]


def begin(db, user, data):
    uid, rid = user.id, str(data.request_id)
    # 同一用户的首轮请求也要串行去重。锁在开始推流前释放。
    db.query(User).filter_by(id=uid).with_for_update().one()
    old = db.query(Message).filter_by(user_id=uid, request_id=rid).with_for_update().all()
    if old:
        first, last = sorted(old, key=lambda m: m.id)
        chat = owned(db, uid, first.conversation_id)
        if first.content != data.message or data.conversation_id not in (None, chat.id):
            raise HTTPException(409, "请求标识已使用")
        return dict(conversation_id=chat.id, message_id=last.id, replay=True), []
    now = datetime.now()
    if data.conversation_id:
        chat = owned(db, uid, data.conversation_id, lock=True)
        last = db.query(Message).filter_by(conversation_id=chat.id).order_by(
            Message.id.desc()).with_for_update().first()
        if last and status(last) == "streaming":
            raise HTTPException(409, "该会话正在生成回答，请稍后再试")
        if last and last.status == "streaming":
            last.status = "interrupted"
    else:
        chat = Conversation(user_id=uid, title=data.message[:24], last_message_time=now)
        db.add(chat)
        db.flush()
    context = history(db, chat.id)
    context.append(HumanMessage(content=data.message))
    chat.last_message_time = now
    keys = dict(user_id=uid, conversation_id=chat.id, request_id=rid)
    question = Message(**keys, role="user", content=data.message, status="completed")
    reply = Message(**keys, role="assistant", content="", status="streaming")
    db.add_all([question, reply])
    db.flush()
    return dict(conversation_id=chat.id, user_message_id=question.id, message_id=reply.id), context


def finish(meta, content, steps, state, proposals):
    with SessionLocal.begin() as db:
        cid = meta["conversation_id"]
        chat = db.query(Conversation).filter_by(id=cid).with_for_update().one()
        msg = db.get(Message, meta["message_id"])
        if msg.status != "streaming" or chat.is_deleted:
            return False
        msg.status, msg.content, msg.tool_steps = state, content, steps
        chat.last_message_time = datetime.now()
        if proposals and state == "completed":
            ids = db.query(Message.id).filter_by(conversation_id=cid)
            db.query(PendingAction).filter(PendingAction.message_id.in_(ids),
                PendingAction.status == "pending").update({"status": "cancelled"}, synchronize_session=False)
            db.add(PendingAction(message_id=msg.id, params=proposals[-1],
                                 expire_time=datetime.now() + timedelta(minutes=15)))
    return True
