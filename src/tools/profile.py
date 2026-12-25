import hashlib
import os

from anthropic import Anthropic
from pydantic import BaseModel, field_validator

from db.users import get_user
from db.profile import EDITABLE, get_profile, update_profile, Level, is_cached, normalize_location, save_profile
from tools import get_tool_context, tool
from utils.cv_pdf import build_cv_pdf
from utils.files import MAX_DOC_CHARS
from utils import responseAiToText

MIN_PROFILE_CHARS = 50

CV_GUIDE = (
    "📄 Panduan CV untuk pencarian lowongan\n"
    "Kirim CV sebagai file PDF/DOCX (atau tempel teksnya di chat). Makin lengkap, makin akurat hasilnya. Sebaiknya memuat:\n"
    "• Jabatan/posisi + lama pengalaman tiap pekerjaan (tahun mulai–selesai)\n"
    "• Keahlian utama (alat, software, sertifikat, bahasa asing)\n"
    "• Pendidikan & sertifikasi\n"
    "• Lokasi domisili (format: Kota, Negara, contoh: Makassar, Indonesia)\n"
    "• Ringkasan singkat atau posisi yang dituju\n\n"
    "Bot memakai CV ini untuk menentukan kata kunci pencarian dan menghitung kecocokan lowongan. "
    "Tidak ada informasi yang dikarang: bagian yang tidak tertulis di CV dibiarkan kosong."
)
# field -> (label, saran jika kosong); dipakai pencarian (kata kunci) & penilaian (sisanya)
_CV_CHECKS = {
    "search_keywords": ("Kata kunci pencarian", "tulis jabatan/posisi yang dituju"),
    "skills": ("Keahlian", "cantumkan keahlian, alat, dan bahasa"),
    "experience_years": ("Lama pengalaman", "cantumkan tahun mulai–selesai tiap pekerjaan"),
    "location": ("Lokasi", "cantumkan dengan format Kota, Negara (contoh: Makassar, Indonesia)"),
    "education": ("Pendidikan", "cantumkan pendidikan terakhir"),
}

def format_cv(profile: dict | None) -> str:
    """Ringkasan profil hasil ekstraksi + bagian yang kosong. Murni teks, tanpa AI."""
    if not profile:
        return CV_GUIDE + "\n\nStatus: belum ada CV. Kirim file CV-mu sekarang."
    skills = profile.get("skills") or {}
    lines = [
        "📄 Profil CV kamu (hasil baca otomatis)",
        f"• Ringkasan: {profile.get('headline') or '-'}",
        f"• Level: {profile.get('level') or '-'}",
        f"• Posisi cocok: {', '.join(profile.get('best_fit_roles') or []) or '-'}",
        f"• Kata kunci pencarian: {', '.join(profile.get('search_keywords') or []) or '-'}",
        f"• Keahlian: {'; '.join(f'{k}: {', '.join(v[:5])}' for k, v in skills.items() if v) or '-'}",
        f"• Soft skill: {', '.join(profile.get('soft_skills') or []) or '-'}",
        f"• Bahasa: {', '.join(profile.get('spoken_languages') or []) or '-'}",
        f"• Pengalaman: {', '.join(f'{k} {v:g} th' for k, v in (profile.get('experience_years') or {}).items()) or '-'}",
        f"• Pendidikan: {', '.join(profile.get('education') or []) or '-'}",
        f"• Lokasi: {profile.get('location') or '-'}",
    ]
    missing = [f"• {label}: {tip}" for key, (label, tip) in _CV_CHECKS.items() if not profile.get(key)]
    if missing:
        lines += ["", "⚠️ Belum terbaca dari CV (hasil lebih akurat jika dilengkapi):", *missing]
    lines += ["", "Salah baca? Kirim CV versi baru, atau minta ubah lewat chat (mis. \"ubah lokasi jadi Bandung, Indonesia\")."]
    return "\n".join(lines)
MODEL_NAME = os.environ.get("AI_MODEL") or "ag/gemini-4-hydrogen-low"


class ProfileAnalysis(BaseModel):
    headline: str
    skills: dict[str, list[str]]
    soft_skills: list[str] = []
    spoken_languages: list[str] = []
    experience_years: dict[str, float]
    level: Level
    best_fit_roles: list[str]
    search_keywords: list[str]
    industries: list[str] = []
    education: list[str] = []
    certifications: list[str] = []
    location: str = ""

    @field_validator("location", mode="before")
    @classmethod
    def _clean_location(cls, v):
        try:
            return normalize_location(v)
        except ValueError:
            return ""


def extract_profile(prompt: str) -> ProfileAnalysis:
    client = Anthropic(
        api_key=os.getenv("AI_API_KEY"),
        base_url=os.getenv("AI_BASE_URL"),
    )
    response = client.messages.create(
        model=MODEL_NAME,
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )
    raw_text = responseAiToText.extract_ai_response(response)
    if not raw_text or not raw_text.strip():
        raise ValueError("Respons AI kosong atau gagal diekstrak.")

    raw_text = raw_text.strip()
    if raw_text.startswith("```"):
        raw_text = raw_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    return ProfileAnalysis.model_validate_json(raw_text)


def build_prompt(profile_text: str) -> str:
    return f"""
Analisis CV/portofolio berikut (profesi apa pun: teknisi, kesehatan, pendidikan, bisnis, kreatif, dll)
dan kembalikan HANYA JSON valid (tanpa markdown/penjelasan) dengan field persis seperti ini:
{{
  "headline": "ringkasan satu baris, misal 'Perawat ICU, 6 tahun'",
  "skills": {{"kategori": ["skill1", "skill2"]}},
  "soft_skills": ["Komunikasi", "Teamwork"],
  "spoken_languages": ["Bahasa Indonesia", "Bahasa Inggris"],
  "experience_years": {{"bidang": 0.0}},
  "level": "entry | junior | mid | senior | lead",
  "best_fit_roles": ["role1", "role2"],
  "search_keywords": ["keyword1", "keyword2"],
  "industries": ["industri1"],
  "education": ["S1 Keperawatan - Universitas X"],
  "certifications": ["sertifikasi1"],
  "location": "Kota, Negara (contoh: Makassar, Indonesia) atau string kosong"
}}

Aturan untuk skills:
- Buat nama kategori sendiri yang sesuai profesi orang ini (misal "klinis", "alat & perangkat lunak", "manajemen", "desain", "bahasa pemrograman").
- "skills" HANYA keahlian teknis/profesi (alat, metode, software, bahasa pemrograman). Jangan taruh soft skill atau bahasa manusia di sini.
- Soft skill (komunikasi, leadership, problem solving, dll) masuk ke "soft_skills".
- Bahasa manusia (Bahasa Indonesia, Inggris, dll) masuk ke "spoken_languages".
- Isi hanya skill yang benar-benar tertulis atau jelas tersirat dari pengalaman.

Aturan untuk level:
- entry: fresh graduate atau belum punya pengalaman kerja berarti.
- junior: di bawah 2 tahun.
- mid: 2 sampai 5 tahun, bekerja mandiri.
- senior: di atas 5 tahun, atau jadi rujukan/mentor di bidangnya.
- lead: memimpin tim/divisi/proyek besar.

Aturan untuk experience_years:
- Gunakan angka eksplisit dari dokumen jika ada.
- Jika tidak ada, hitung estimasi (angka desimal, tahun) per bidang keahlian HANYA dari periode kerja yang benar-benar memakai bidang itu.
- Periode paralel/tumpang tindih dalam satu bidang tidak dihitung ganda.

Aturan untuk search_keywords:
- Maksimal 6-8 kata kunci unik berupa judul pekerjaan/peran yang dipakai di lowongan nyata.
- DILARANG duplikat atau sinonim hampir sama (pilih salah satu).
- Fokus pada peran inti dan spesialisasi, bukan nama perusahaan, bukan istilah terlalu umum.

Aturan untuk location:
- Isi HANYA jika domisili kandidat tertulis eksplisit di dokumen, wajib format "Kota, Negara" (contoh: "Makassar, Indonesia").
- JANGAN menebak lokasi dari nama kampus, kantor, atau bahasa dokumen. Jika tidak tertulis eksplisit atau tidak lengkap, isi "".

Aturan umum:
- Field yang tidak ada di dokumen: isi list kosong atau string kosong, jangan mengarang.

Dokumen:
{profile_text}
"""


def compute_hash(prompt: str) -> str:
    return hashlib.sha256(f"{MODEL_NAME}\n{prompt}".encode("utf-8")).hexdigest()


def extract_and_save_profile(user_id: str, profile_text: str) -> dict:
    prompt = build_prompt(profile_text)
    current_hash = compute_hash(prompt)

    if is_cached(user_id, current_hash):
        return {"cached": True, "profile": get_profile(user_id)}

    profile = extract_profile(prompt)
    data = profile.model_dump()
    save_profile(user_id, data, source_hash=current_hash, model=MODEL_NAME)
    return {"cached": False, "profile": data}


@tool(
    "profile",
    (
        "Kelola profil pencarian kerja user: get, extract, update, guide, atau template. "
        "Jika user bertanya cara/format/isi CV, WAJIB panggil guide (panduan + tombol template dikirim otomatis; jangan mengarang struktur CV sendiri). "
        "Jika user minta template/contoh file CV, panggil template (mengirim PDF template; terisi dari profil jika sudah ada). "
        "Aturan extract: gunakan hanya untuk CV/resume/portofolio (bukan invoice, laporan, atau tabel umum). "
        "Jika user mengirim file PDF/DOCX/teks berisi CV, WAJIB panggil extract di giliran yang sama karena isi file tidak tersimpan di riwayat chat. "
        "Gunakan update untuk mengubah sebagian field (misal location atau preferences) tanpa analisis ulang. "
        "Khusus field location wajib format 'Kota, Negara' (contoh: 'Makassar, Indonesia'); jika user hanya menyebut kota, tanyakan negaranya dulu sebelum memanggil update."
    ),
    {
        "action": {"type": "string", "enum": ["get", "extract", "update", "guide", "template"]},
        "profile_text": {
            "type": "string",
            "description": "Teks lengkap CV/portofolio user (wajib untuk action=extract, min 50 karakter)",
        },
        "fields": {
            "type": "object",
            "description": f"Field yang diubah untuk action=update. Pilihan: {', '.join(sorted(EDITABLE))}. Field location wajib format 'Kota, Negara'.",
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

    if action == "guide":
        pending_actions.append({
            "label": "Mau template CV-nya?",
            "buttons": [("📥 Unduh template CV (PDF)", "cv:tpl")],
            "reply": CV_GUIDE,
        })
        return {"ok": True, "note": "Panduan CV + tombol unduh template sudah dikirim ke user. Jangan panggil tool lagi dan jangan menulis ulang panduannya."}

    if action == "template":
        pending_actions.append({
            "document": build_cv_pdf(get_profile(user_id), name=(get_user(user_id) or {}).get("name", "")),
            "filename": "template_cv.pdf",
            "caption": "Template CV (1 halaman, ramah ATS). Isi bagian [..], simpan, lalu kirim balik ke sini.",
        })
        return {"ok": True, "note": "File template sudah dikirim. Beri tahu user dalam 1 kalimat: isi bagian [..] lalu kirim balik untuk dianalisis. Jangan panggil tool lagi."}

    if action == "get":
        doc = get_profile(user_id)
        if not doc:
            return {"found": False, "note": "Profil belum ada. Minta user kirim file CV (PDF/DOCX) atau teks CV; arahkan ke /cv untuk panduan isi CV."}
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
            "summary": format_cv(res["profile"]),
            "note": "Selesai. Jangan panggil profile lagi. Relay `summary` apa adanya ke user (termasuk bagian yang belum terbaca).",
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

