from datetime import datetime, timezone
from db.db import get_db

PERSONA_FILES = ("SOUL.md", "USER.md", "MEMORY.md")

def get_persona() -> dict[str, str]:
    docs = get_db()["persona"].find({"_id": {"$in": list(PERSONA_FILES)}})
    return {d["_id"]: d.get("content", "") for d in docs}

def save_persona(name: str, content: str, mode: str = "append") -> bool:
    if name not in PERSONA_FILES:
        return False
    content = content.strip()
    if mode != "replace":
        old = (get_db()["persona"].find_one({"_id": name}) or {}).get("content", "").strip()
        content = f"{old}\n- {content}".strip()
    get_db()["persona"].update_one({"_id": name}, {"$set": {"content": content}}, upsert=True)
    return True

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

def get_chat_history(chat_id: int, limit: int = 20) -> list[dict]:
    doc = get_db()["chat_history"].find_one({"_id": chat_id}, {"messages": {"$slice": -limit}})
    if not doc:
        return []
    return [{"role": m["role"], "content": m["content"]} for m in doc.get("messages", [])]


def append_chat_messages(chat_id: int, new_messages: list[dict], max_history: int = 20):
    now = datetime.now(timezone.utc)
    stamped = [{**m, "ts": now} for m in new_messages]
    get_db()["chat_history"].update_one(
        {"_id": chat_id},
        {"$push": {"messages": {"$each": stamped, "$slice": -max_history}}},
        upsert=True,
    )