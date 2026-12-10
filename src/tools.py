import json

from db.store import PERSONA_FILES, get_jobs, get_profile, save_persona

TOOLS: list[dict] = []
_HANDLERS = {}


def tool(name: str, description: str, properties: dict | None = None, required: list[str] | None = None):
    """Daftarkan fungsi sebagai tool AI: schema masuk TOOLS, fungsi masuk _HANDLERS."""
    def register(fn):
        TOOLS.append({
            "name": name,
            "description": description,
            "input_schema": {
                "type": "object",
                "properties": properties or {},
                **({"required": required} if required else {}),
            },
        })
        _HANDLERS[name] = fn
        return fn
    return register


def run_tool(name: str, args: dict, pending_actions: list) -> str:
    handler = _HANDLERS.get(name)
    if handler is None:
        return _dump({"error": f"Tool {name} tidak dikenal"})
    try:
        return _dump(handler(args, pending_actions))
    except Exception as e:
        return _dump({"error": f"{type(e).__name__}: {e}"})


def _dump(data) -> str:
    return json.dumps(data, default=str, ensure_ascii=False)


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


@tool(
    "propose_job_action",
    "Tampilkan tombol Setuju/Tolak ke user untuk satu lowongan. Tidak mengubah database.",
    {
        "job_id": {"type": "string"},
        "label": {"type": "string", "description": "Judul singkat lowongan & perusahaan"},
    },
    ["job_id", "label"],
)
def _propose_job_action(args, pending_actions):
    pending_actions.append(args)
    return {"queued": True, "note": "Tombol konfirmasi akan dikirim ke user."}


@tool(
    "get_jobs",
    "Ambil daftar lowongan dari database berdasarkan status dan batas jumlah.",
    {
        "status": {"type": "string", "enum": ["new", "approved", "rejected"]},
        "min_score": {"type": "number"},
        "limit": {"type": "integer"},
    },
)
def _get_jobs(args, pending_actions):
    return get_jobs(
        status=args.get("status", "new"),
        min_score=args.get("min_score", 0.0),
        limit=min(args.get("limit", 10), 20),
    )


@tool("get_profile", "Ambil profil kandidat saat ini dari database.")
def _get_profile(args, pending_actions):
    return get_profile()
