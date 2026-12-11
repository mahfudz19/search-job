from db.store import get_jobs, get_profile
from tools import tool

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
