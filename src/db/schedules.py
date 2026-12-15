from datetime import datetime
from typing import TypedDict
from zoneinfo import ZoneInfo

from bson import ObjectId
from bson.errors import InvalidId

from db.db import get_db

_WIB = ZoneInfo("Asia/Jakarta")


class ScheduleDoc(TypedDict, total=False):
    id: str
    user_id: str
    chat_id: int
    time: str
    days: list[str]
    prompt: str
    enabled: bool
    last_run: str | None


def _col():
    return get_db()["schedules"]


def _user_ref(user_id: str) -> ObjectId | str:
    return ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id


def _oid(schedule_id: str) -> ObjectId | None:
    try:
        return ObjectId(schedule_id)
    except InvalidId:
        return None


def _serialize(doc: dict) -> ScheduleDoc:
    d = {**doc, "id": str(doc["_id"])}
    d.pop("_id", None)
    if "user_id" in d and d["user_id"] is not None:
        d["user_id"] = str(d["user_id"])
    return d  # type: ignore[return-value]


def get_schedules(user_id: str) -> list[ScheduleDoc]:
    return [_serialize(d) for d in _col().find({"user_id": _user_ref(user_id)}).sort("time", 1)]


def get_enabled_schedules() -> list[ScheduleDoc]:
    return [_serialize(d) for d in _col().find({"enabled": True}).sort("time", 1)]


def add_schedule(
    user_id: str,
    chat_id: int,
    time_str: str,
    prompt: str,
    days: list[str] | None = None,
) -> str:
    now = datetime.now(_WIB)
    t = time_str.strip()
    # jika jam sudah lewat hari ini, jadwalkan mulai besok agar tidak langsung terpicu mundur
    last_run = now.strftime("%Y-%m-%d") if t <= now.strftime("%H:%M") else None
    doc = {
        "user_id": _user_ref(user_id),
        "chat_id": chat_id,
        "time": t,
        "days": [d.strip().lower() for d in (days or []) if d.strip()],
        "prompt": prompt.strip(),
        "enabled": True,
        "last_run": last_run,
    }
    res = _col().insert_one(doc)
    return str(res.inserted_id)


def update_schedule(schedule_id: str, user_id: str, **fields) -> bool:
    oid = _oid(schedule_id)
    if oid is None:
        return False
    allowed = {k: v for k, v in fields.items() if k in ("time", "days", "prompt", "enabled") and v is not None}
    if not allowed:
        return False
    if "time" in allowed:
        now = datetime.now(_WIB)
        allowed["last_run"] = None if allowed["time"] > now.strftime("%H:%M") else now.strftime("%Y-%m-%d")
    return _col().update_one({"_id": oid, "user_id": _user_ref(user_id)}, {"$set": allowed}).matched_count == 1


def delete_schedule(schedule_id: str, user_id: str) -> bool:
    oid = _oid(schedule_id)
    if oid is None:
        return False
    return _col().delete_one({"_id": oid, "user_id": _user_ref(user_id)}).deleted_count == 1


def mark_schedule_run(schedule_id: str, run_date: str) -> bool:
    oid = _oid(schedule_id)
    if oid is None:
        return False
    return _col().update_one({"_id": oid}, {"$set": {"last_run": run_date}}).matched_count == 1
