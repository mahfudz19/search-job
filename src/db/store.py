from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from bson import ObjectId
from bson.errors import InvalidId
from db.db import get_db

_WIB = ZoneInfo("Asia/Jakarta")


def get_profile():
    return get_db()["profile"].find_one({"_id": "current"})


def get_jobs(status="new", min_score=0.0, limit=10):
    cursor = (get_db()["jobs"]
              .find({"status": status, "score": {"$gte": min_score}})
              .sort("score", -1)
              .limit(limit))
    return list(cursor)


def set_job_status(job_id: str, status: str) -> bool:
    result = get_db()["jobs"].update_one({"id": job_id}, {"$set": {"status": status}})
    return result.matched_count == 1


def get_schedules(chat_id: int | None = None, only_enabled: bool = False) -> list[dict]:
    query: dict = {}
    if chat_id is not None:
        query["chat_id"] = chat_id
    if only_enabled:
        query["enabled"] = True
    docs = []
    for d in get_db()["schedules"].find(query).sort("time", 1):
        d["id"] = str(d.pop("_id"))
        docs.append(d)
    return docs


def add_schedule(chat_id: int, time_str: str, prompt: str, days: list[str] | None = None) -> str:
    now = datetime.now(_WIB)
    t = time_str.strip()
    # jika jam sudah lewat hari ini, jadwalkan mulai besok agar tidak langsung terpicu mundur
    last_run = now.strftime("%Y-%m-%d") if t <= now.strftime("%H:%M") else None
    doc = {
        "chat_id": chat_id,
        "time": t,
        "days": [d.strip().lower() for d in (days or []) if d.strip()],
        "prompt": prompt.strip(),
        "enabled": True,
        "last_run": last_run,
    }
    res = get_db()["schedules"].insert_one(doc)
    return str(res.inserted_id)


def update_schedule(schedule_id: str, chat_id: int | None = None, **fields) -> bool:
    try:
        oid = ObjectId(schedule_id)
    except InvalidId:
        return False
    allowed = {k: v for k, v in fields.items() if k in ("time", "days", "prompt", "enabled") and v is not None}
    if not allowed:
        return False
    if "time" in allowed:
        now = datetime.now(_WIB)
        allowed["last_run"] = None if allowed["time"] > now.strftime("%H:%M") else now.strftime("%Y-%m-%d")
    query: dict = {"_id": oid}
    if chat_id is not None:
        query["chat_id"] = chat_id
    return get_db()["schedules"].update_one(query, {"$set": allowed}).matched_count == 1


def delete_schedule(schedule_id: str, chat_id: int | None = None) -> bool:
    try:
        oid = ObjectId(schedule_id)
    except InvalidId:
        return False
    query: dict = {"_id": oid}
    if chat_id is not None:
        query["chat_id"] = chat_id
    return get_db()["schedules"].delete_one(query).deleted_count == 1


def mark_schedule_run(schedule_id: str, run_date: str) -> bool:
    try:
        oid = ObjectId(schedule_id)
    except InvalidId:
        return False
    res = get_db()["schedules"].update_one({"_id": oid}, {"$set": {"last_run": run_date}})
    return res.matched_count == 1