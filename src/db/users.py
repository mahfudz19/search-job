import re
from datetime import datetime, timezone
from typing import Literal, TypedDict, get_args

from bson import ObjectId
from bson.errors import InvalidId

from db.db import get_db

Status = Literal["pending", "approved", "rejected", "blocked"]
Role = Literal["admin", "user"]
VALID_STATUSES: tuple[str, ...] = get_args(Status)
VALID_ROLES: tuple[str, ...] = get_args(Role)

DEFAULT_DAILY_TOKEN_LIMIT = 50_000


class GoogleAuthDoc(TypedDict, total=False):
    email: str
    refresh_token_enc: str
    scopes: list[str]
    connected_at: datetime


class UserDoc(TypedDict, total=False):
    _id: str
    telegram_id: int
    username: str
    name: str
    status: Status
    role: Role
    google: GoogleAuthDoc | None
    daily_token_limit: int
    created_at: datetime
    approved_at: datetime | None


def _col():
    return get_db()["users"]


def _oid(user_id: str) -> ObjectId | None:
    try:
        return ObjectId(user_id)
    except InvalidId:
        return None


def _serialize(doc: dict | None) -> UserDoc | None:
    if doc is None:
        return None
    return {**doc, "_id": str(doc["_id"])}  # type: ignore[return-value]


def get_user(user_id: str) -> UserDoc | None:
    oid = _oid(user_id)
    if oid is None:
        return None
    return _serialize(_col().find_one({"_id": oid}))


def get_user_by_telegram(telegram_id: int) -> UserDoc | None:
    return _serialize(_col().find_one({"telegram_id": telegram_id}))


def is_approved_telegram(telegram_id: int) -> bool:
    return _col().count_documents({"telegram_id": telegram_id, "status": "approved"}, limit=1) == 1


def create_pending_telegram_user(telegram_id: int, username: str, name: str) -> UserDoc | None:
    """Daftarkan user Telegram baru sebagai pending. Return doc jika baru dibuat, None jika sudah ada."""
    doc = {
        "_id": ObjectId(),
        "telegram_id": telegram_id,
        "username": username,
        "name": name,
        "status": "pending",
        "role": "user",
        "google": None,
        "daily_token_limit": DEFAULT_DAILY_TOKEN_LIMIT,
        "created_at": datetime.now(timezone.utc),
        "approved_at": None,
    }
    res = _col().update_one(
        {"telegram_id": telegram_id},
        {"$setOnInsert": doc},
        upsert=True,
    )
    return _serialize(doc) if res.upserted_id is not None else None


def ensure_admin_telegram_user(telegram_id: int, username: str, name: str) -> UserDoc:
    """Pastikan admin memiliki dokumen di koleksi users (untuk simpan token Google, dll)."""
    existing = get_user_by_telegram(telegram_id)
    if existing:
        if existing.get("role") != "admin" or existing.get("status") != "approved":
            _col().update_one(
                {"telegram_id": telegram_id},
                {"$set": {"role": "admin", "status": "approved"}},
            )
            existing = {**existing, "role": "admin", "status": "approved"}
        return existing
    now = datetime.now(timezone.utc)
    doc = {
        "_id": ObjectId(),
        "telegram_id": telegram_id,
        "username": username,
        "name": name,
        "status": "approved",
        "role": "admin",
        "google": None,
        "daily_token_limit": DEFAULT_DAILY_TOKEN_LIMIT,
        "created_at": now,
        "approved_at": now,
    }
    _col().insert_one(doc)
    return _serialize(doc)  # type: ignore[return-value]


def set_user_status(user_id: str, status: Status) -> bool:
    oid = _oid(user_id)
    if oid is None:
        return False
    fields: dict = {"status": status}
    if status == "approved":
        fields["approved_at"] = datetime.now(timezone.utc)
    return _col().update_one({"_id": oid}, {"$set": fields}).matched_count == 1


def update_user(
    user_id: str,
    status: Status | None = None,
    role: Role | None = None,
    name: str | None = None,
) -> bool:
    oid = _oid(user_id)
    if oid is None:
        return False
    fields: dict = {}
    if status is not None:
        if status not in VALID_STATUSES:
            raise ValueError(f"status harus salah satu dari {VALID_STATUSES}")
        fields["status"] = status
        if status == "approved":
            fields["approved_at"] = datetime.now(timezone.utc)
    if role is not None:
        if role not in VALID_ROLES:
            raise ValueError(f"role harus salah satu dari {VALID_ROLES}")
        fields["role"] = role
    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("name tidak boleh kosong")
        fields["name"] = cleaned
    if not fields:
        return False
    return _col().update_one({"_id": oid}, {"$set": fields}).matched_count == 1


def list_users(
    name: str | None = None,
    status: Status | None = None,
    role: Role | None = None,
    limit: int = 20,
) -> list[UserDoc]:
    query: dict = {}
    if name and name.strip():
        query["name"] = {"$regex": re.escape(name.strip()), "$options": "i"}
    if status is not None:
        query["status"] = status
    if role is not None:
        query["role"] = role
    return [_serialize(d) for d in _col().find(query).sort("created_at", -1).limit(limit)]  # type: ignore[misc]


def save_google_tokens(
    user_id: str,
    email: str,
    refresh_token_enc: str,
    scopes: list[str],
) -> bool:
    oid = _oid(user_id)
    if oid is None:
        return False
    google: GoogleAuthDoc = {
        "email": email,
        "refresh_token_enc": refresh_token_enc,
        "scopes": scopes,
        "connected_at": datetime.now(timezone.utc),
    }
    return _col().update_one({"_id": oid}, {"$set": {"google": google}}).matched_count == 1


def get_google_refresh_token(user_id: str) -> str | None:
    oid = _oid(user_id)
    if oid is None:
        return None
    doc = _col().find_one({"_id": oid}, {"google.refresh_token_enc": 1})
    return (doc or {}).get("google", {}).get("refresh_token_enc") if doc and doc.get("google") else None


def get_google_scopes(user_id: str) -> list[str]:
    oid = _oid(user_id)
    if oid is None:
        return []
    doc = _col().find_one({"_id": oid}, {"google.scopes": 1})
    return (doc or {}).get("google", {}).get("scopes", []) if doc and doc.get("google") else []


def clear_google_tokens(user_id: str) -> bool:
    oid = _oid(user_id)
    if oid is None:
        return False
    return _col().update_one({"_id": oid}, {"$set": {"google": None}}).matched_count == 1
