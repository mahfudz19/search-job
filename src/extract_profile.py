import os
from pathlib import Path
from dotenv import load_dotenv
from anthropic import Anthropic
from pydantic import BaseModel

from utils import responseAiToText

load_dotenv()

# 1. Definisikan struktur JSON yang wajib dipenuhi (untuk validasi)
class ProfileAnalysis(BaseModel):
    skills: dict[str, list[str]]
    experience_years: dict[str, float]
    level:str
    best_fit_roles: list[str]
    search_keywords: list[str]

# 2. Baca file portfolio.md
portfolio_text = Path("portfolio.md").read_text(encoding="utf-8")

client = Anthropic(
    api_key=os.getenv("AI_API_KEY"),
    base_url=os.getenv("AI_BASE_URL")
)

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

Portofolio:
{portfolio_text}
"""

response = client.messages.create(
    model="ag/gemini-4-hydrogen-low",
    max_tokens=100,
    messages=[{ "role": "user", "content": prompt }]
)

raw_text = responseAiToText.extract_ai_response(response)
assert raw_text, "Respons AI kosong"
raw_text = raw_text.strip()

if raw_text.startswith("```"):
    raw_text = raw_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

profile = ProfileAnalysis.model_validate_json(raw_text)

# Buat folder data/ jika belum ada, lalu tulis ke data/profile.json
output_path = Path("data/profile.json")
output_path.parent.mkdir(parents=True, exist_ok=True)
output_path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")

print(f"Berhasil disimpan ke {output_path}")
