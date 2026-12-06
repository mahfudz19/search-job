import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Literal

from anthropic import Anthropic
from dotenv import load_dotenv
from pydantic import BaseModel

from utils import responseAiToText

load_dotenv()

MODEL_NAME = "ag/gemini-4-hydrogen-low"


# 1. Definisikan struktur JSON yang wajib dipenuhi (untuk validasi)
class ProfileAnalysis(BaseModel):
    skills: dict[str, list[str]]
    experience_years: dict[str, float]
    level: Literal["junior", "mid", "senior"]
    best_fit_roles: list[str]
    search_keywords: list[str]


# 2. Baca file portfolio.md dan bangun prompt terlebih dahulu
portfolio_text = Path("portfolio.md").read_text(encoding="utf-8")

prompt = f"""
Analisis portofolio berikut dan kembalikan HANYA JSON valid (tanpa markdown/penjelasan)
dengan field persis seperti ini:
{{
  "skills": {{"kategori": ["skill1", "skill2"]}},
  "experience_years": {{"bidang": 0.0}},
  "level": "junior | mid | senior",
  "best_fit_roles": ["role1", "role2"],
  "search_keywords": ["keyword1", "keyword2"]
}}

Aturan untuk skills:
- Kelompokkan skill ke dalam kategori: "languages", "frontend", "backend", "database", "cloud_devops", "integrations", "concepts", "soft_skills", "spoken_languages".
- Sertakan kapabilitas teknis spesifik yang menonjol ke kategori terkait (misal: "Custom UI Component Library" di "frontend").
- Masukkan konsep engineering dan metodologi (seperti OOP, Dependency Injection, RESTful APIs, Microservices) ke dalam "concepts".
- Masukkan kepemimpinan, mentoring, dan komunikasi ke dalam "soft_skills".
- Masukkan bahasa manusia/komunikasi (seperti Bahasa Indonesia, Bahasa Inggris) ke dalam "spoken_languages", bukan "soft_skills".

Aturan untuk level:
- junior: di bawah 2 tahun pengalaman, belum memimpin desain sistem.
- mid: 2 sampai 5 tahun, mengerjakan fitur end-to-end secara mandiri.
- senior: di atas 5 tahun, atau memimpin arsitektur dan membimbing orang lain.

Aturan untuk experience_years:
- Jika durasi pengalaman per bidang sudah disebutkan secara eksplisit di dalam portofolio, gunakan angka yang terdeskripsi tersebut.
- Jika TIDAK disebutkan secara eksplisit, hitung estimasi durasi pengalaman (dalam `<angka desimal>` tahun) per bidang keahlian (contoh: "Full Stack Development", "Frontend Development", "Backend Development", "Cloud & DevOps").
- PENTING: Hitung durasi HANYA dari periode pengalaman kerja yang secara nyata menggunakan bidang/teknologi tersebut. JANGAN menyamaratakan total lama karier ke semua bidang (misal, jika Cloud & DevOps hanya dikerjakan di posisi tertentu, hitung durasi posisi tersebut saja).
- Pastikan periode kerja yang berjalan paralel/tumpang tindih tidak dihitung ganda dalam satu bidang yang sama.

Aturan untuk search_keywords:
- Maksimal 6-8 kata kunci yang saling unik.
- DILARANG memasukkan kata kunci duplikat atau sinonim yang hampir sama (misal: pilih salah satu antara "Full Stack Developer" atau "Full Stack Engineer", jangan keduanya).
- Fokus HANYA pada peran dan teknologi inti (misal: "Full Stack Developer", "Software Engineer", "TypeScript Developer", "Node.js Developer", "Next.js Developer", "React Developer", "PHP Developer").
- JANGAN masukkan nama perusahaan/integrasi pihak ketiga (seperti Xendit, Google Workspace, PDDIKTI).
- JANGAN masukkan istilah terlalu umum yang menarik role non-web/lain (seperti Docker, REST API, System Architect).

Portofolio:
{portfolio_text}
"""

# 3. Buat hash dari kombinasi nama model + prompt (yang sudah mencakup portfolio_text)
output_path = Path("data/profile.json")
hash_payload = f"{MODEL_NAME}\n{prompt}"
current_hash = hashlib.sha256(hash_payload.encode("utf-8")).hexdigest()

if output_path.exists():
    existing = json.loads(output_path.read_text(encoding="utf-8"))
    if existing.get("source_hash") == current_hash:
        print("Portfolio, prompt, dan model tidak berubah. Menggunakan profile.json yang sudah ada.")
        sys.exit(0)

# 4. Panggil API AI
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

# 5. Validasi dan simpan hasil
profile = ProfileAnalysis.model_validate_json(raw_text)

data = profile.model_dump()
data["source_hash"] = current_hash
data["model"] = MODEL_NAME

output_path.parent.mkdir(parents=True, exist_ok=True)
output_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

print(f"Berhasil disimpan ke {output_path}")