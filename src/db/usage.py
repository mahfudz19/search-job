from datetime import datetime, timezone
from typing import TypedDict
from zoneinfo import ZoneInfo

from bson import ObjectId

from db.db import get_db

_WIB = ZoneInfo("Asia/Jakarta")


class UsageDailyDoc(TypedDict, total=False):
    _id: str
    user_id: str
    date: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    requests: int
    updated_at: datetime


def _col():
    return get_db()["usage_daily"]


def _user_ref(user_id: str) -> ObjectId | str:
    return ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id


def today_wib() -> str:
    return datetime.now(_WIB).strftime("%Y-%m-%d")


def add_usage(
    user_id: str,
    input_tokens: int,
    output_tokens: int,
    date_str: str | None = None,
) -> None:
    d = date_str or today_wib()
    ref = _user_ref(user_id)
    total = input_tokens + output_tokens
    _col().update_one(
        {"user_id": ref, "date": d},
        {
            "$inc": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total,
                "requests": 1,
            },
            "$set": {"updated_at": datetime.now(timezone.utc)},
            "$setOnInsert": {"user_id": ref, "date": d},
        },
        upsert=True,
    )


def get_daily_usage(user_id: str, date_str: str | None = None) -> UsageDailyDoc | None:
    d = date_str or today_wib()
    return _col().find_one({"user_id": _user_ref(user_id), "date": d})


def get_used_tokens(user_id: str, date_str: str | None = None) -> int:
    doc = _col().find_one({"user_id": _user_ref(user_id), "date": date_str or today_wib()}, {"total_tokens": 1})
    return int((doc or {}).get("total_tokens", 0))


def check_quota(user_id: str, limit: int, min_tokens: int = 1000) -> tuple[bool, int]:
    """Return (boleh_lanjut, total_terpakai_hari_ini)."""
    used = get_used_tokens(user_id)
    return (limit - used) >= min_tokens, used


def list_daily_usage(date_str: str | None = None, limit: int = 20) -> list[UsageDailyDoc]:
    d = date_str or today_wib()
    return list(_col().find({"date": d}).sort("total_tokens", -1).limit(limit))
