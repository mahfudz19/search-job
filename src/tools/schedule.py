import re

from db.schedules import add_schedule, delete_schedule, get_schedules, update_schedule
from tools import get_tool_context, tool

_VALID_DAYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}


def _normalize_time(val: str) -> str | None:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", val.strip())
    if not m:
        return None
    h, mn = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mn <= 59):
        return None
    return f"{h:02d}:{mn:02d}"


@tool(
    "schedule",
    "Kelola jadwal otomatis Telegram: list, create, update, atau delete.",
    {
        "action": {"type": "string", "enum": ["list", "create", "update", "delete"]},
        "time": {"type": "string", "description": "Jam WIB format HH:MM, contoh 07:00 (create/update)"},
        "days": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Hari opsional: mon..sun. Kosong = setiap hari (create/update)",
        },
        "prompt": {"type": "string", "description": "Instruksi untuk AI saat jadwal tiba (create/update)"},
        "enabled": {"type": "boolean", "description": "Aktif/nonaktif (update)"},
        "schedule_id": {"type": "string", "description": "ID jadwal (update/delete)"},
    },
    ["action"],
)
def _schedule(args, pending_actions):
    action = args["action"]
    ctx = get_tool_context()
    user_id = ctx.get("user_id")
    chat_id = ctx.get("chat_id")
    if not user_id:
        return {"error": "user_id tidak tersedia"}

    if action == "list":
        return {
            "schedules": get_schedules(user_id),
            "note": "Selesai. Jangan panggil schedule lagi dengan parameter sama, langsung balas ke user.",
        }

    if action == "create":
        if not ctx.get("scopes"):
            return {"error": "Belum /login Google. Arahkan user kirim /login dulu. Jangan panggil schedule lagi."}
        if chat_id is None:
            return {"error": "chat_id tidak tersedia untuk membuat jadwal"}
        time_str = _normalize_time(str(args.get("time") or ""))
        if not time_str:
            return {"error": "Format time harus HH:MM (00:00-23:59)"}
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return {"error": "Field prompt wajib diisi"}
        days = [str(d).strip().lower() for d in (args.get("days") or []) if str(d).strip()]
        bad_days = [d for d in days if d not in _VALID_DAYS]
        if bad_days:
            return {"error": f"Hari tidak valid: {', '.join(bad_days)}. Gunakan mon..sun"}
        sid = add_schedule(user_id, chat_id, time_str, prompt, days)
        return {
            "ok": True,
            "id": sid,
            "time": time_str,
            "days": days,
            "prompt": prompt,
            "note": "Selesai. Jangan panggil schedule lagi, langsung balas ke user.",
        }

    if action == "update":
        sid = str(args.get("schedule_id") or "").strip()
        if not sid:
            return {"error": "Field schedule_id wajib diisi"}
        fields: dict = {}
        if "time" in args:
            t = _normalize_time(str(args["time"] or ""))
            if not t:
                return {"error": "Format time harus HH:MM (00:00-23:59)"}
            fields["time"] = t
        if "days" in args:
            days = [str(d).strip().lower() for d in (args["days"] or []) if str(d).strip()]
            bad = [d for d in days if d not in _VALID_DAYS]
            if bad:
                return {"error": f"Hari tidak valid: {', '.join(bad)}. Gunakan mon..sun"}
            fields["days"] = days
        if "prompt" in args:
            p = str(args["prompt"] or "").strip()
            if not p:
                return {"error": "Field prompt tidak boleh kosong"}
            fields["prompt"] = p
        if "enabled" in args:
            fields["enabled"] = bool(args["enabled"])
        if not fields:
            return {"error": "Tidak ada field yang diubah"}
        if not update_schedule(sid, user_id, **fields):
            return {"error": "Jadwal tidak ditemukan"}
        return {"ok": True, "id": sid, "note": "Selesai. Jangan panggil schedule lagi, langsung balas ke user.", **fields}

    if action == "delete":
        sid = str(args.get("schedule_id") or "").strip()
        if not sid:
            return {"error": "Field schedule_id wajib diisi"}
        if not delete_schedule(sid, user_id):
            return {"error": "Jadwal tidak ditemukan"}
        return {"ok": True, "deleted": sid}

    return {"error": f"Action {action} tidak dikenal"}
