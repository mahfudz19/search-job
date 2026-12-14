from datetime import datetime, timezone
from typing import Literal, TypedDict

from bson import ObjectId

from db.db import get_db


class ChatMessage(TypedDict, total=False):
    role: Literal["user", "assistant"]
    content: str
    ts: datetime


class ChatHistoryDoc(TypedDict, total=False):
    _id: str
    user_id: str
    messages: list[ChatMessage]
    updated_at: datetime


def _col():
    return get_db()["chat_history"]


def _user_ref(user_id: str) -> ObjectId | str:
    return ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id


def get_chat_history(user_id: str, limit: int = 20) -> list[dict]:
    doc = _col().find_one({"user_id": _user_ref(user_id)}, {"messages": {"$slice": -limit}})
    if not doc:
        return []
    return [{"role": m["role"], "content": m["content"]} for m in doc.get("messages", [])]


def append_chat_messages(user_id: str, new_messages: list[dict], max_history: int = 20) -> None:
    now = datetime.now(timezone.utc)
    stamped = [{**m, "ts": now} for m in new_messages]
    _col().update_one(
        {"user_id": _user_ref(user_id)},
        {
            "$push": {"messages": {"$each": stamped, "$slice": -max_history}},
            "$set": {"updated_at": now},
        },
        upsert=True,
    )


def clear_chat_history(user_id: str) -> bool:
    return _col().delete_one({"user_id": _user_ref(user_id)}).deleted_count == 1
