import asyncio
import logging

from db.profile import get_profile
from get_job.scoring_client import list_scored_jobs
from tools import get_tool_context, tool
from tools.finance import stash_pending

log = logging.getLogger(__name__)
_JOB_FIELDS = ("title", "company", "location", "score", "apply_url")

@tool(
    "job",
    "Cari lowongan kerja (LinkedIn) sesuai CV user, hitung kecocokan, dan lihat daftar lowongan paling cocok. "
    "search/score hanya menampilkan tombol konfirmasi (proses jalan di background setelah user menekan tombol); "
    "list/status langsung membalas.",
    {
        "action": {"type": "string", "enum": ["search", "score", "list", "status"]},
        "location": {"type": "string", "description": "Lokasi pencarian untuk action=search (opsional)"},
        "limit": {"type": "integer", "description": "Jumlah lowongan untuk action=list (default 10, maks 20)"},
    },
    ["action"],
)
def _job(args, pending_actions):
    from bot.jobs import active_stage, busy_text  # lazy: bot.jobs -> agent -> tools (siklus impor)

    user_id = get_tool_context().get("user_id")
    if not user_id:
        return {"error": "user_id tidak tersedia"}
    action = args["action"]

    if action == "status":
        stage = active_stage(user_id)
        return {"running": stage is not None, "stage": stage}

    if action == "list":
        limit = max(1, min(int(args.get("limit") or 10), 20))
        try:
            jobs = asyncio.run(list_scored_jobs(user_id, limit))
        except Exception as e:
            log.error("job list user %s gagal: %s", user_id, e)
            return {"error": "Gagal mengambil daftar lowongan dari server. Beri tahu user, coba lagi nanti. Jangan panggil tool lagi."}
        if not jobs:
            return {"count": 0, "note": "Belum ada lowongan yang dihitung kecocokannya. Tawarkan untuk mencari lowongan."}
        return {
            "count": len(jobs),
            "jobs": [{k: j.get(k) for k in _JOB_FIELDS} for j in jobs],
            "note": "Tampilkan urut dari yang paling cocok: skor (0-1) sebagai persen, judul - perusahaan, dan link apply_url.",
        }

    if action not in ("search", "score"):
        return {"error": f"Aksi {action} tidak dikenal"}

    if active_stage(user_id):
        return {"error": busy_text(user_id), "busy": True, "note": "Jangan panggil tool lagi, beri tahu user proses masih berjalan."}

    profile = get_profile(user_id)
    if action == "search":
        if not (profile or {}).get("search_keywords"):
            return {"error": "Kata kunci pencarian belum ada. Minta user mengirim CV (PDF atau DOCX) dulu; arahkan ke /cv untuk panduan isi CV. Jangan panggil tool lagi."}
        token = stash_pending(user_id, {"kind": "job_search", "location": (args.get("location") or "").strip()})
        buttons = [("▶️ Mulai cari", f"jobsrch:go:{token}"), ("❌ Batal", f"jobsrch:no:{token}")]
        label = "Cari lowongan baru di LinkedIn" + (f" ({args['location'].strip()})" if (args.get("location") or "").strip() else "") + "? Prosesnya beberapa menit."
    else:
        if not profile:
            return {"error": "Profil belum ada. Minta user mengirim CV (PDF atau DOCX) dulu; arahkan ke /cv untuk panduan isi CV. Jangan panggil tool lagi."}
        buttons = [("▶️ Hitung kecocokan", "jobdet:score"), ("❌ Batal", "jobdet:done")]
        label = "Hitung kecocokan lowongan dengan profilmu?"

    pending_actions.append({"label": label, "buttons": buttons, "reply": "Konfirmasi dulu ya:"})
    return {"needs_confirmation": True, "note": "Tombol konfirmasi sudah dikirim ke user. Jangan panggil tool job lagi."}
