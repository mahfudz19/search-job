from db.profile import EDITABLE, get_profile, update_profile
from get_job.extract_profile import extract_and_save_profile
from tools import get_tool_context, tool
from utils.files import MAX_DOC_CHARS

MIN_PROFILE_CHARS = 50


@tool(
    "profile",
    (
        "Kelola profil pencarian kerja user: get, extract, atau update. "
        "Aturan extract: gunakan hanya untuk CV/resume/portofolio (bukan invoice, laporan, atau tabel umum). "
        "Jika user mengirim file PDF/DOCX/teks berisi CV, WAJIB panggil extract di giliran yang sama karena isi file tidak tersimpan di riwayat chat. "
        "Gunakan update untuk mengubah sebagian field (misal location atau preferences) tanpa analisis ulang."
    ),
    {
        "action": {"type": "string", "enum": ["get", "extract", "update"]},
        "profile_text": {
            "type": "string",
            "description": "Teks lengkap CV/portofolio user (wajib untuk action=extract, min 50 karakter)",
        },
        "fields": {
            "type": "object",
            "description": f"Field yang diubah untuk action=update. Pilihan: {', '.join(sorted(EDITABLE))}",
        },
    },
    ["action"],
)
def _profile(args, pending_actions):
    ctx = get_tool_context()
    user_id = ctx.get("user_id")
    if not user_id:
        return {"error": "user_id tidak tersedia"}

    action = args["action"]

    if action == "get":
        doc = get_profile(user_id)
        if not doc:
            return {"found": False, "note": "Profil belum ada. Minta user kirim teks atau file CV/PDF/DOCX."}
        return {"found": True, "profile": doc}

    if action == "extract":
        text = args.get("profile_text")
        if not isinstance(text, str) or len(text.strip()) < MIN_PROFILE_CHARS:
            return {"error": f"profile_text minimal {MIN_PROFILE_CHARS} karakter agar layak dianalisis sebagai CV/profil."}
        text = text.strip()[:MAX_DOC_CHARS]
        res = extract_and_save_profile(user_id, text)
        return {
            "ok": True,
            **res,
            "note": "Selesai. Jangan panggil profile lagi, langsung sampaikan ringkasan profil ke user.",
        }

    if action == "update":
        fields = args.get("fields")
        if not isinstance(fields, dict) or not fields:
            return {"error": f"fields wajib berupa object berisi minimal 1 key dari: {sorted(EDITABLE)}"}
        if not update_profile(user_id, fields):
            return {"error": "Profil belum ada. Lakukan extract CV/portofolio dulu sebelum update."}
        updated = sorted(k for k in fields if k in EDITABLE)
        return {
            "ok": True,
            "updated": updated,
            "note": "Selesai. Jangan panggil profile lagi, langsung konfirmasi perubahan ke user.",
        }

    return {"error": f"action tidak dikenal: {action}"}

