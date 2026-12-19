"""明确的实验室预约由业务数据直接回答，其他问题继续走 LangGraph。"""
from datetime import datetime, timedelta
import re

from app.common.exceptions import BusinessException
from app.database import SessionLocal
from app.models.lab import Lab
from app.models.equipment import Equipment
from app.schemas.reservation import ReservationCreateRequest
from app.services import reservation_service


DAY = re.compile(r"今天|明天|后天|\d{4}-\d{1,2}-\d{1,2}")
RANGE = re.compile(r"(\d{1,2}:\d{2})(?:到|至|[-~–—～])(\d{1,2}:\d{2})")
REQUEST = re.compile(r"(?:请)?(?:帮我|我要|我想|想)?(?:预约|预订)(?:一下)?(.+)")
RESOURCE = re.compile(r"([^，,。]{1,48}实验室)(\d+号楼)?(?:[，,的]([^，,。]{1,50}))?")


def proposal(db, data):
    lab, equipment = reservation_service.validate_reservation(db, data)
    return dict(**data.model_dump(), lab_name=lab.name,
                equipment_name=equipment.name if equipment else None)


def _target(db, text, previous, today):
    """只接受完整匹配，避免丢弃用户的设备、地点或其他附加要求。"""
    time_range = RANGE.fullmatch(text)
    if time_range and previous:
        lab = db.get(Lab, previous["lab_id"])
        device_id = previous["equipment_id"]
        device = db.get(Equipment, device_id) if device_id is not None else None
        if (not lab or lab.name != previous["lab_name"] or
                (device_id is not None and (not device or device.lab_id != lab.id
                                            or device.name != previous["equipment_name"]))):
            raise BusinessException("实验室或设备信息已变化，请重新指定预约对象。")
        return lab, device, previous["date"], time_range

    request = REQUEST.fullmatch(text)
    if not request:
        return None
    body = request[1]
    days = DAY.findall(body)
    if len(days) != 1 or len(RANGE.findall(body)) > 1:
        return None
    time_range = RANGE.search(body)
    name = RANGE.sub("", DAY.sub("", body)).strip("的，,")
    resource = RESOURCE.fullmatch(name)
    if not resource:
        return None
    day = days[0]
    if day in ("今天", "明天", "后天"):
        day = (today + timedelta(days=("今天", "明天", "后天").index(day))).isoformat()
    else:
        try:
            day = datetime.strptime(day, "%Y-%m-%d").date().isoformat()
        except ValueError:
            raise BusinessException("日期无效，请检查年月日。") from None

    labs = db.query(Lab).filter_by(name=resource[1]).all()
    if resource[2]:
        labs = [lab for lab in labs if lab.location == resource[2]]
    if len(labs) != 1:
        return None
    lab = labs[0]
    device = None
    if resource[3]:
        devices = db.query(Equipment).filter_by(lab_id=lab.id, name=resource[3]).all()
        if len(devices) != 1:
            return None
        device = devices[0]
    return lab, device, day, time_range


def _suggestions(db, lab, day, equipment_id, now):
    # 只列出一小时示例，保留现有业务规则（相接的起止点也视作冲突）。
    busy = reservation_service.busy_reservations(db, lab.id, day, equipment_id).all()
    start = datetime.strptime(day + " " + (lab.open_time or "00:00")[:5], "%Y-%m-%d %H:%M")
    close = datetime.strptime(day + " " + (lab.close_time or "23:59")[:5], "%Y-%m-%d %H:%M")
    slots = []
    while start + timedelta(hours=1) <= close and len(slots) < 4:
        end = start + timedelta(hours=1)
        left, right = start.strftime("%H:%M"), end.strftime("%H:%M")
        if start > now and not any(r.start_time <= right and r.end_time >= left for r in busy):
            slots.append(f"{left}-{right}")
            start = end
        else:
            start += timedelta(minutes=30)
    return slots


def reply(history):
    text = re.sub(r"\s+", "", history[-1].content).replace("：", ":").rstrip("。！!")
    previous = history[-2].response_metadata.get("booking") if len(history) >= 2 else None
    if not (REQUEST.fullmatch(text) or (previous and RANGE.fullmatch(text))):
        return None
    now = datetime.now()
    with SessionLocal() as db:
        try:
            target = _target(db, text, previous, now.date())
        except BusinessException as exc:
            return exc.message, None, None
        if not target:
            return None
        lab, device, day, times = target
        if lab.status != 1 or (device and device.status != 1):
            return "该实验室已关闭或设备正在维修，请更换预约对象。", None, None
        if day < now.date().isoformat() or (day == now.date().isoformat() and
                lab.close_time and lab.close_time <= now.strftime("%H:%M")):
            return f"{day} 的预约时间已过，请换个日期。", None, None

        context = dict(lab_id=lab.id, lab_name=lab.name, date=day,
                       equipment_id=device.id if device else None,
                       equipment_name=device.name if device else None)
        name = lab.name + (f"（{lab.location}）" if lab.location else "")
        if device:
            name += " · " + device.name
        prefix = ""
        if times:
            try:
                start, end = [datetime.strptime(t, "%H:%M").strftime("%H:%M") for t in times.groups()]
                data = ReservationCreateRequest(**context, start_time=start, end_time=end)
                card = proposal(db, data)
                return f"已核对 {name} {day} {start}–{end} 的可用性。请检查下方卡片，点击「确认预约」后才会提交。", None, card
            except BusinessException as exc:
                prefix = exc.message + "。\n\n"
            except ValueError:
                prefix = "时间无效，请使用 24 小时制。\n\n"

        slots = _suggestions(db, lab, day, context["equipment_id"], now)
        hours = f"{lab.open_time or '00:00'}–{lab.close_time or '23:59'}"
        msg = f"{prefix}{name}在 {day} 的开放时间为 **{hours}**。"
        if slots:
            msg += "\n\n请选择以下一小时时段，或直接回复其他起止时间（例如 " + slots[0] + "）。"
        else:
            msg += "\n\n暂未找到合适的一小时时段。可回复其他起止时间（HH:MM-HH:MM），或换个日期。"
        return msg, dict(**context, slots=slots), None
