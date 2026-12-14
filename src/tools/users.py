from db.users import (
    VALID_ROLES,
    VALID_STATUSES,
    get_user,
    get_user_by_telegram,
    list_users,
    update_user,
)
from tools import get_tool_context, tool


def _public_user(doc: dict | None) -> dict | None:
    if doc is None:
        return None
    google = doc.get("google") or {}
    return {
        "id": doc.get("_id"),
        "telegram_id": doc.get("telegram_id"),
        "username": doc.get("username", ""),
        "name": doc.get("name", ""),
        "status": doc.get("status"),
        "role": doc.get("role"),
        "daily_token_limit": doc.get("daily_token_limit"),
        "google_connected": bool(google),
        "google_email": google.get("email"),
        "created_at": doc.get("created_at"),
        "approved_at": doc.get("approved_at"),
    }


@tool(
    "get_my_profile",
    "Ambil data profil akun milik user yang sedang chat.",
)
def _get_my_profile(args, pending_actions):
    ctx = get_tool_context()
    user_id = ctx.get("user_id")
    if not user_id:
        return {"error": "user_id tidak tersedia"}
    doc = get_user(user_id)
    if doc:
        return _public_user(doc)
    return {
        "id": user_id,
        "role": ctx.get("role", "user"),
        "note": "Akun aktif (belum memiliki dokumen di koleksi users).",
    }


@tool(
    "get_user",
    "Ambil satu data user berdasarkan user_id atau telegram_id. Khusus admin.",
    {
        "user_id": {"type": "string", "description": "ID user internal (ObjectId hex)"},
        "telegram_id": {"type": "integer", "description": "Telegram ID user"},
    },
    roles=("admin",),
)
def _get_user(args, pending_actions):
    if args.get("user_id"):
        doc = get_user(args["user_id"])
    elif args.get("telegram_id") is not None:
        doc = get_user_by_telegram(int(args["telegram_id"]))
    else:
        return {"error": "Isi user_id atau telegram_id"}
    return _public_user(doc) or {"error": "User tidak ditemukan"}


@tool(
    "list_users",
    "Ambil daftar user dengan filter opsional nama, status, dan role. Khusus admin.",
    {
        "name": {"type": "string", "description": "Filter sebagian nama user (case-insensitive)"},
        "status": {"type": "string", "enum": list(VALID_STATUSES)},
        "role": {"type": "string", "enum": list(VALID_ROLES)},
        "limit": {"type": "integer"},
    },
    roles=("admin",),
)
def _list_users(args, pending_actions):
    docs = list_users(
        name=args.get("name"),
        status=args.get("status"),
        role=args.get("role"),
        limit=min(args.get("limit", 20), 50),
    )
    return [_public_user(d) for d in docs]


@tool(
    "update_user",
    "Ubah status, role, atau nama user berdasarkan user_id. Khusus admin.",
    {
        "user_id": {"type": "string", "description": "ID user internal (ObjectId hex)"},
        "status": {"type": "string", "enum": list(VALID_STATUSES)},
        "role": {"type": "string", "enum": list(VALID_ROLES)},
        "name": {"type": "string", "description": "Nama baru user"},
    },
    ["user_id"],
    roles=("admin",),
)
def _update_user(args, pending_actions):
    ok = update_user(
        args["user_id"],
        status=args.get("status"),
        role=args.get("role"),
        name=args.get("name"),
    )
    if not ok:
        return {"updated": False, "error": "User tidak ditemukan atau tidak ada field yang diubah"}
    return {"updated": True, "user": _public_user(get_user(args["user_id"]))}
