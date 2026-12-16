import json
import re
from datetime import datetime, timedelta
from itertools import zip_longest
from zoneinfo import ZoneInfo

from bson import ObjectId

from db.db import get_db
from db.finance_settings import normalize_key

USER_DATASETS: tuple[str, ...] = ("finance", "transactions", "schedules", "profile", "usage_daily")
ADMIN_DATASETS: tuple[str, ...] = ("users", "users_usage", "jobs", "chat_history")

_WIB = ZoneInfo("Asia/Jakarta")
_MAX_LIMIT = 5000


def _user_ref(user_id: str) -> ObjectId | str:
    return ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id


def _cell(val):
    if val is None:
        return ""
    if isinstance(val, datetime):
        dt = val.astimezone(_WIB) if val.tzinfo else val
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, ObjectId):
        return str(val)
    if isinstance(val, (list, dict)):
        return json.dumps(val, ensure_ascii=False, default=str)
    return val


def _limit(filters: dict) -> int:
    try:
        n = int(filters.get("limit") or _MAX_LIMIT)
    except (TypeError, ValueError):
        n = _MAX_LIMIT
    return max(1, min(n, _MAX_LIMIT))


def _date_range(filters: dict) -> dict | None:
    rng: dict = {}
    if filters.get("date_from"):
        rng["$gte"] = datetime.fromisoformat(str(filters["date_from"]).strip()[:10]).replace(tzinfo=_WIB)
    if filters.get("date_to"):
        end = datetime.fromisoformat(str(filters["date_to"]).strip()[:10]).replace(tzinfo=_WIB) + timedelta(days=1)
        rng["$lt"] = end
    return rng or None


def _target_uid(user_id: str, role: str, scope: str, filters: dict) -> ObjectId | str | None:
    if role != "admin":
        return _user_ref(user_id)
    if filters.get("target_user_id"):
        return _user_ref(str(filters["target_user_id"]).strip())
    if scope == "all":
        return None
    return _user_ref(user_id)


def _export_transactions(db, uid, filters: dict, include_uid: bool) -> list[list]:
    q: dict = {}
    if uid is not None:
        q["user_id"] = uid
    if filters.get("book"):
        q["book"] = normalize_key(str(filters["book"]))
    if filters.get("type") in ("income", "expense"):
        q["type"] = filters["type"]
    if filters.get("category"):
        q["category"] = normalize_key(str(filters["category"]))
    if filters.get("source"):
        q["source"] = str(filters["source"]).strip()
    if rng := _date_range(filters):
        q["occurred_at"] = rng
    amt: dict = {}
    if filters.get("amount_min") is not None:
        amt["$gte"] = int(filters["amount_min"])
    if filters.get("amount_max") is not None:
        amt["$lte"] = int(filters["amount_max"])
    if amt:
        q["amount"] = amt
    if filters.get("search"):
        q["note"] = {"$regex": re.escape(str(filters["search"]).strip()), "$options": "i"}

    cols = ["id", *(["user_id"] if include_uid else []), "occurred_at", "book", "type", "amount", "category", "note", "source", "external_id", "created_at"]
    rows: list[list] = [cols]
    for d in db["transactions"].find(q).sort("occurred_at", -1).limit(_limit(filters)):
        rows.append([
            str(d.get("_id", "")),
            *([_cell(d.get("user_id"))] if include_uid else []),
            _cell(d.get("occurred_at")),
            _cell(d.get("book")),
            _cell(d.get("type")),
            int(d.get("amount") or 0),
            _cell(d.get("category")),
            _cell(d.get("note")),
            _cell(d.get("source")),
            _cell(d.get("external_id")),
            _cell(d.get("created_at")),
        ])
    return rows


def _export_finance_settings(db, uid, include_uid: bool) -> list[list]:
    q = {"user_id": uid} if uid is not None else {}
    cols = [*([ "user_id"] if include_uid else []), "book", "is_default", "income_category", "expense_category"]
    rows: list[list] = [cols]
    for d in db["finance_settings"].find(q).limit(_MAX_LIMIT):
        u = _cell(d.get("user_id"))
        books = d.get("books") or []
        default_book = d.get("default_book", "")
        cats = d.get("categories") or {}
        for b, inc, exp in zip_longest(books, cats.get("income") or [], cats.get("expense") or [], fillvalue=""):
            is_def = ("YA" if b == default_book else "TIDAK") if b else ""
            rows.append([*([u] if include_uid else []), b, is_def, inc, exp])
    return rows


def _export_schedules(db, uid, filters: dict, include_uid: bool) -> list[list]:
    q = {"user_id": uid} if uid is not None else {}
    if filters.get("search"):
        q["prompt"] = {"$regex": re.escape(str(filters["search"]).strip()), "$options": "i"}
    cols = ["id", *(["user_id"] if include_uid else []), "time", "days", "prompt", "enabled", "last_run"]
    rows: list[list] = [cols]
    for d in db["schedules"].find(q).sort("time", 1).limit(_limit(filters)):
        rows.append([
            str(d.get("_id", "")),
            *([_cell(d.get("user_id"))] if include_uid else []),
            _cell(d.get("time")),
            ", ".join(d.get("days") or []),
            _cell(d.get("prompt")),
            bool(d.get("enabled", True)),
            _cell(d.get("last_run")),
        ])
    return rows


def _export_profile(db, uid, filters: dict, include_uid: bool) -> list[list]:
    q = {"user_id": uid} if uid is not None else {}
    cols = [*([ "user_id"] if include_uid else []), "headline", "level", "location", "best_fit_roles", "skills", "updated_at"]
    rows: list[list] = [cols]
    for d in db["profile"].find(q).limit(_limit(filters)):
        rows.append([
            *([_cell(d.get("user_id"))] if include_uid else []),
            _cell(d.get("headline")),
            _cell(d.get("level")),
            _cell(d.get("location")),
            _cell(d.get("best_fit_roles")),
            _cell(d.get("skills")),
            _cell(d.get("updated_at")),
        ])
    return rows


def _export_usage_daily(db, uid, filters: dict, include_uid: bool) -> list[list]:
    q: dict = {}
    if uid is not None:
        q["user_id"] = uid
    d_rng: dict = {}
    if filters.get("date_from"):
        d_rng["$gte"] = str(filters["date_from"]).strip()[:10]
    if filters.get("date_to"):
        d_rng["$lte"] = str(filters["date_to"]).strip()[:10]
    if d_rng:
        q["date"] = d_rng

    cols = [*([ "user_id"] if include_uid else []), "date", "input_tokens", "output_tokens", "total_tokens", "requests", "updated_at"]
    rows: list[list] = [cols]
    for d in db["usage_daily"].find(q).sort("date", -1).limit(_limit(filters)):
        rows.append([
            *([_cell(d.get("user_id"))] if include_uid else []),
            _cell(d.get("date")),
            int(d.get("input_tokens") or 0),
            int(d.get("output_tokens") or 0),
            int(d.get("total_tokens") or 0),
            int(d.get("requests") or 0),
            _cell(d.get("updated_at")),
        ])
    return rows


def _user_query(filters: dict) -> dict:
    q: dict = {}
    if filters.get("target_user_id"):
        q["_id"] = _user_ref(str(filters["target_user_id"]).strip())
    if filters.get("status"):
        q["status"] = str(filters["status"]).strip()
    if filters.get("role"):
        q["role"] = str(filters["role"]).strip()
    if filters.get("search"):
        rx = {"$regex": re.escape(str(filters["search"]).strip()), "$options": "i"}
        q["$or"] = [{"name": rx}, {"username": rx}]
    return q


def _export_users(db, filters: dict) -> list[list]:
    cols = ["id", "telegram_id", "username", "name", "status", "role", "google_email", "daily_token_limit", "created_at", "approved_at"]
    rows: list[list] = [cols]
    # wajib buang refresh_token_enc agar secret OAuth tidak pernah ikut ter-export
    for d in db["users"].find(_user_query(filters), {"google.refresh_token_enc": 0}).sort("created_at", -1).limit(_limit(filters)):
        rows.append([
            str(d.get("_id", "")),
            _cell(d.get("telegram_id")),
            _cell(d.get("username")),
            _cell(d.get("name")),
            _cell(d.get("status")),
            _cell(d.get("role")),
            _cell((d.get("google") or {}).get("email")),
            int(d.get("daily_token_limit") or 0),
            _cell(d.get("created_at")),
            _cell(d.get("approved_at")),
        ])
    return rows


def _export_users_usage(db, filters: dict) -> list[list]:
    match: dict = {}
    d_rng: dict = {}
    if filters.get("date_from"):
        d_rng["$gte"] = str(filters["date_from"]).strip()[:10]
    if filters.get("date_to"):
        d_rng["$lte"] = str(filters["date_to"]).strip()[:10]
    if d_rng:
        match["date"] = d_rng

    pipeline = [
        *([{"$match": match}] if match else []),
        {"$group": {
            "_id": "$user_id",
            "total_tokens": {"$sum": "$total_tokens"},
            "input_tokens": {"$sum": "$input_tokens"},
            "output_tokens": {"$sum": "$output_tokens"},
            "requests": {"$sum": "$requests"},
        }},
    ]
    usage_map = {str(r["_id"]): r for r in db["usage_daily"].aggregate(pipeline)}

    cols = ["id", "name", "username", "status", "role", "daily_token_limit", "total_tokens", "input_tokens", "output_tokens", "requests"]
    rows: list[list] = [cols]
    for u in db["users"].find(_user_query(filters), {"google.refresh_token_enc": 0}).sort("created_at", -1).limit(_limit(filters)):
        uid = str(u.get("_id", ""))
        us = usage_map.get(uid, {})
        rows.append([
            uid,
            _cell(u.get("name")),
            _cell(u.get("username")),
            _cell(u.get("status")),
            _cell(u.get("role")),
            int(u.get("daily_token_limit") or 0),
            int(us.get("total_tokens") or 0),
            int(us.get("input_tokens") or 0),
            int(us.get("output_tokens") or 0),
            int(us.get("requests") or 0),
        ])
    return rows


def _export_jobs(db, filters: dict) -> list[list]:
    q: dict = {}
    if filters.get("status"):
        q["status"] = str(filters["status"]).strip()
    if filters.get("search"):
        rx = {"$regex": re.escape(str(filters["search"]).strip()), "$options": "i"}
        q["$or"] = [{"title": rx}, {"company": rx}]
    cols = ["id", "title", "company", "location", "status", "score", "url", "created_at"]
    rows: list[list] = [cols]
    for d in db["jobs"].find(q).sort("created_at", -1).limit(_limit(filters)):
        rows.append([
            _cell(d.get("id") or d.get("_id")),
            _cell(d.get("title")),
            _cell(d.get("company")),
            _cell(d.get("location")),
            _cell(d.get("status")),
            _cell(d.get("score")),
            _cell(d.get("url")),
            _cell(d.get("created_at")),
        ])
    return rows


def _export_chat_history(db, uid, filters: dict) -> list[list]:
    q = {"user_id": uid} if uid is not None else {}
    search = str(filters.get("search") or "").strip().lower()
    limit = _limit(filters)
    cols = ["user_id", "role", "content", "ts"]
    rows: list[list] = [cols]
    for d in db["chat_history"].find(q).limit(limit):
        u = _cell(d.get("user_id"))
        for m in d.get("messages") or []:
            content = str(m.get("content") or "")
            if search and search not in content.lower():
                continue
            rows.append([u, _cell(m.get("role")), content, _cell(m.get("ts"))])
            if len(rows) - 1 >= limit:
                return rows
    return rows


def fetch_export_data(
    dataset: str,
    *,
    user_id: str,
    role: str = "user",
    scope: str = "self",
    filters: dict | None = None,
) -> dict:
    if dataset not in USER_DATASETS and dataset not in ADMIN_DATASETS:
        raise ValueError(f"Dataset '{dataset}' tidak dikenal.")
    filters = filters or {}
    if role != "admin" and (dataset in ADMIN_DATASETS or scope == "all" or filters.get("target_user_id")):
        raise PermissionError("Akses ditolak: hanya admin yang boleh export data lintas user/admin.")

    db = get_db()
    uid = _target_uid(user_id, role, scope, filters)
    include_uid = uid is None

    if dataset == "finance":
        sheets = {
            "transactions": _export_transactions(db, uid, filters, include_uid),
            "finance_settings": _export_finance_settings(db, uid, include_uid),
        }
    elif dataset == "transactions":
        sheets = {"transactions": _export_transactions(db, uid, filters, include_uid)}
    elif dataset == "schedules":
        sheets = {"schedules": _export_schedules(db, uid, filters, include_uid)}
    elif dataset == "profile":
        sheets = {"profile": _export_profile(db, uid, filters, include_uid)}
    elif dataset == "usage_daily":
        sheets = {"usage_daily": _export_usage_daily(db, uid, filters, include_uid)}
    elif dataset == "users":
        sheets = {"users": _export_users(db, filters)}
    elif dataset == "users_usage":
        sheets = {"users_usage": _export_users_usage(db, filters)}
    elif dataset == "jobs":
        sheets = {"jobs": _export_jobs(db, filters)}
    else:
        sheets = {"chat_history": _export_chat_history(db, uid, filters)}

    total_rows = sum(max(len(rows) - 1, 0) for rows in sheets.values())
    stamp = datetime.now(_WIB).strftime("%Y%m%d_%H%M")
    return {
        "title": f"Export {dataset} ({stamp})",
        "filename": f"export_{dataset}_{stamp}.xlsx",
        "sheets": sheets,
        "total_rows": total_rows,
    }
