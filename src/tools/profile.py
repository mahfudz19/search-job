import hashlib
import os

from anthropic import Anthropic
from pydantic import BaseModel

from db.profile import EDITABLE, get_profile, update_profile, Level, get_profile, is_cached, save_profile
from tools import get_tool_context, tool
from utils.files import MAX_DOC_CHARS
from utils import responseAiToText

MIN_PROFILE_CHARS = 50
MODEL_NAME = os.environ.get("AI_MODEL") or "ag/gemini-4-hydrogen-low"


class ProfileAnalysis(BaseModel):
    headline: str
    skills: dict[str, list[str]]
    experience_years: dict[str, float]
    level: Level
    best_fit_roles: list[str]
    search_keywords: list[str]
    industries: list[str] = []
    education: list[str] = []
    certifications: list[str] = []
    location: str = ""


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
  "experience_years": {{"bidang": 0.0}},
  "level": "entry | junior | mid | senior | lead",
  "best_fit_roles": ["role1", "role2"],
  "search_keywords": ["keyword1", "keyword2"],
  "industries": ["industri1"],
  "education": ["S1 Keperawatan - Universitas X"],
  "certifications": ["sertifikasi1"],
  "location": "kota/negara atau kosong"
}}

Aturan untuk skills:
- Buat nama kategori sendiri yang sesuai profesi orang ini (misal "klinis", "alat & perangkat lunak", "manajemen", "desain", "bahasa pemrograman").
- Wajib ada kategori "soft_skills" jika ada, dan "spoken_languages" untuk bahasa manusia (Bahasa Indonesia, Inggris, dll), bukan di soft_skills.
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

