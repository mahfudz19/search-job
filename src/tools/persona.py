from db.store import PERSONA_FILES, save_persona
from tools import tool

@tool(
    "update_persona",
    "Perbarui file persona (SOUL.md, USER.md, atau MEMORY.md) saat user meminta mengubah karakter, info diri, atau mengingat sesuatu.",
    {
        "filename": {"type": "string", "enum": list(PERSONA_FILES)},
        "content": {"type": "string", "description": "Teks baru yang akan ditambahkan atau menggantikan isi file"},
        "mode": {"type": "string", "enum": ["append", "replace"], "default": "append"},
    },
    ["filename", "content"],
)
def _update_persona(args, pending_actions):
    mode = args.get("mode", "append")
    if not save_persona(args["filename"], args["content"], mode):
        return {"error": "File tidak diizinkan"}
    return {
        "ok": True,
        "file": args["filename"],
        "mode": mode,
        "note": "Selesai. Jangan panggil update_persona lagi, langsung balas ke user.",
    }
