from db.export import ADMIN_DATASETS, USER_DATASETS, fetch_export_data
from tools import get_tool_context, require_scope, tool
from utils.export import build_google_sheet, build_xlsx
from utils.google_oauth import has_access

_ALL_DATASETS = USER_DATASETS + ADMIN_DATASETS


def _resolve_format(requested: str | None, scopes: list[str] | None) -> str:
    if requested in ("xlsx", "gsheet"):
        return requested
    if scopes is not None and has_access(scopes, "sheets", write=True) and has_access(scopes, "drive"):
        return "gsheet"
    return "xlsx"


@tool(
    "export",
    (
        "Export data database ke Google Sheet atau Excel (.xlsx). "
        "Aturan hemat token: hanya panggil 1 kali; jangan sebut parameter default jika user tidak meminta; "
        "return hanya metadata (isi data tidak masuk ke chat)."
    ),
    {
        "dataset": {
            "type": "string",
            "enum": list(_ALL_DATASETS),
            "description": (
                "Preset data: finance (transactions+finance_settings), transactions, schedules, profile, usage_daily. "
                "Khusus admin: users, users_usage (users+usage_daily), jobs, chat_history."
            ),
        },
        "format": {
            "type": "string",
            "enum": ["xlsx", "gsheet"],
            "description": "Opsional. Default gsheet jika sudah login izin Sheets+Drive, selain itu xlsx.",
        },
        "scope": {
            "type": "string",
            "enum": ["self", "all"],
            "description": "Default self (data user sendiri). Gunakan all hanya untuk admin yang minta semua user.",
        },
        "filters": {
            "type": "object",
            "description": "Filter opsional terstruktur",
            "properties": {
                "date_from": {"type": "string", "description": "YYYY-MM-DD"},
                "date_to": {"type": "string", "description": "YYYY-MM-DD inklusif"},
                "book": {"type": "string"},
                "type": {"type": "string", "enum": ["income", "expense"]},
                "category": {"type": "string"},
                "source": {"type": "string", "enum": ["text", "photo", "voice", "email"]},
                "amount_min": {"type": "integer"},
                "amount_max": {"type": "integer"},
                "status": {"type": "string"},
                "role": {"type": "string"},
                "target_user_id": {"type": "string", "description": "Khusus admin"},
                "search": {"type": "string", "description": "Kata kunci teks di note/name/title"},
                "limit": {"type": "integer", "description": "Maks baris (default 5000)"},
            },
        },
    },
)
def _export(args, pending_actions):
    ctx = get_tool_context()
    user_id = ctx.get("user_id")
    role = ctx.get("role") or "user"
    scopes = ctx.get("scopes")
    if not user_id:
        return {"error": "user_id tidak tersedia"}

    dataset = (args.get("dataset") or "").strip()
    if not dataset:
        buttons = [
            ("📊 Keuangan", "exp:finance"),
            ("📅 Jadwal", "exp:schedules"),
            ("👤 Profil", "exp:profile"),
        ]
        if role == "admin":
            buttons.append(("🛡 Data Users", "exp:users"))
        pending_actions.append({
            "label": "Pilih data yang ingin di-export:",
            "buttons": buttons,
            "reply": "Pilih jenis data di bawah:",
        })
        return {"needs_choice": True, "note": "Tombol pilihan sudah dikirim. Jangan panggil export lagi."}

    if dataset not in _ALL_DATASETS:
        return {"error": f"Dataset '{dataset}' tidak dikenal. Jangan panggil export lagi."}

    scope = args.get("scope") or "self"
    filters = dict(args.get("filters") or {})
    if role != "admin" and (dataset in ADMIN_DATASETS or scope == "all" or filters.get("target_user_id")):
        return {"error": "Akses ditolak: hanya admin yang boleh export data lintas user/admin. Jangan panggil export lagi."}

    fmt = _resolve_format(args.get("format"), scopes)
    if fmt == "gsheet":
        if denied := require_scope(pending_actions, "sheets", write=True):
            return denied
        if denied := require_scope(pending_actions, "drive", write=False):
            return denied

    data = fetch_export_data(dataset, user_id=user_id, role=role, scope=scope, filters=filters)
    total_rows = int(data.get("total_rows") or 0)
    if total_rows == 0:
        return {"ok": False, "rows": 0, "note": "Data kosong untuk filter tersebut. Jangan panggil export lagi, beri tahu user."}

    if fmt == "gsheet":
        url = build_google_sheet(user_id, data["title"], data["sheets"])
        return {
            "ok": True,
            "dataset": dataset,
            "format": "gsheet",
            "rows": total_rows,
            "url": url,
            "note": "Selesai. Berikan link Google Sheet ke user dalam 1 kalimat.",
        }

    bio = build_xlsx(data["sheets"])
    pending_actions.append({
        "document": bio,
        "filename": data["filename"],
        "caption": f"Export {dataset} ({total_rows} baris)",
    })
    return {
        "ok": True,
        "dataset": dataset,
        "format": "xlsx",
        "rows": total_rows,
        "filename": data["filename"],
        "note": "File sudah dikirim. Balas 1 kalimat singkat.",
    }
