from db.persona import GLOBAL_FILES, PERSONA_FILES, save_persona
from tools import get_tool_context, tool

@tool(
    "update_persona",
    "Perbarui file persona (SOUL.md khusus admin, USER.md atau MEMORY.md milik user) saat user meminta mengubah karakter, info diri, atau mengingat sesuatu.",
    {
        "filename": {"type": "string", "enum": list(PERSONA_FILES)},
        "content": {"type": "string", "description": "Teks baru yang akan ditambahkan atau menggantikan isi file"},
        "mode": {"type": "string", "enum": ["append", "replace"], "default": "append"},
    },
    ["filename", "content"],
)
def _update_persona(args, pending_actions):
    ctx = get_tool_context()
    filename = args["filename"]
    if filename in GLOBAL_FILES and ctx.get("role") != "admin":
        return {"error": "Akses ditolak: hanya admin yang boleh mengubah SOUL.md"}

    mode = args.get("mode", "append")
    if not save_persona(filename, args["content"], user_id=ctx.get("user_id"), mode=mode):
        return {"error": "File tidak diizinkan atau user_id tidak tersedia"}
    return {
        "ok": True,
        "file": filename,
        "mode": mode,
        "note": "Selesai. Jangan panggil update_persona lagi, langsung balas ke user.",
    }
