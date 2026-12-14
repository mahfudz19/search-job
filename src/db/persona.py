from datetime import datetime, timezone
from typing import Literal, TypedDict

from bson import ObjectId

from db.db import get_db

PERSONA_FILES = ("SOUL.md", "USER.md", "MEMORY.md")
GLOBAL_FILES = ("SOUL.md",)
USER_FILES = ("USER.md", "MEMORY.md")

PersonaName = Literal["SOUL.md", "USER.md", "MEMORY.md"]


class PersonaDoc(TypedDict, total=False):
    _id: str
    user_id: str | None
    name: PersonaName
    content: str
    updated_at: datetime


def _col():
    return get_db()["persona"]


def _user_ref(user_id: str | None) -> ObjectId | str | None:
    if user_id is None:
        return None
    return ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id


def _owner_for(name: str, user_id: str | None) -> ObjectId | str | None:
    return None if name in GLOBAL_FILES else _user_ref(user_id)


def get_persona(user_id: str | None = None) -> dict[str, str]:
    filters: list[dict] = [{"user_id": None, "name": {"$in": list(GLOBAL_FILES)}}]
    if user_id is not None:
        filters.append({"user_id": _user_ref(user_id), "name": {"$in": list(USER_FILES)}})
    docs = _col().find({"$or": filters})
    return {d["name"]: d.get("content", "") for d in docs}


def get_persona_file(name: str, user_id: str | None = None) -> str:
    if name not in PERSONA_FILES:
        return ""
    if name in USER_FILES and not user_id:
        return ""
    doc = _col().find_one({"user_id": _owner_for(name, user_id), "name": name})
    return (doc or {}).get("content", "")


def save_persona(name: str, content: str, user_id: str | None = None, mode: str = "append") -> bool:
    if name not in PERSONA_FILES:
        return False
    if name in USER_FILES and not user_id:
        return False

    owner = _owner_for(name, user_id)
    query = {"user_id": owner, "name": name}
    content = content.strip()
    if mode != "replace":
        old = (_col().find_one(query) or {}).get("content", "").strip()
        content = f"{old}\n- {content}".strip()

    _col().update_one(
        query,
        {
            "$set": {"content": content, "updated_at": datetime.now(timezone.utc)},
            "$setOnInsert": {"user_id": owner, "name": name},
        },
        upsert=True,
    )
    return True


def delete_persona_file(name: str, user_id: str | None = None) -> bool:
    if name not in PERSONA_FILES:
        return False
    if name in USER_FILES and not user_id:
        return False
    return _col().delete_one({"user_id": _owner_for(name, user_id), "name": name}).deleted_count == 1
