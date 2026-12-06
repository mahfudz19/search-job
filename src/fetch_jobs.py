import json
import os
from datetime import date
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from dotenv import load_dotenv

load_dotenv()

app_id = os.getenv('ADZUNA_APP_ID')
app_key = os.getenv('ADZUNA_APP_KEY')
assert app_id and app_key, "Isi ADZUNA_APP_ID dan ADZUNA_APP_KEY di .env"

# 1. Baca search_keywords dari data/profile.json
profile = json.loads(Path("data/profile.json").read_text(encoding="utf-8"))
keywords: list[str] = profile["search_keywords"]

# 2. Panggil API Adzuna (negara: sg) untuk setiap kata kunci
raw_results = {}
for kw in keywords:
    params = urlencode({
        "app_id": app_id,
        "app_key": app_key,
        "what": kw,
        # "content-type": "application/json",
    })
    url = f"https://api.adzuna.com/v1/api/jobs/sg/search/1?{params}"

    with urlopen(url, timeout=15) as resp:
        raw_results[kw] = json.loads(resp.read().decode("utf-8"))

    print(F"[{kw}] -> {len(raw_results[kw].get('results', []))} lowongan")

# 3. Simpan respons mentah ke data/raw/YYYY-MM-DD.json
output_path = Path("data/raw") / f"api.adzuna.com-{date.today().isoformat()}.json"
output_path.parent.mkdir(parents=True, exist_ok=True)
output_path.write_text(json.dumps(raw_results, indent=2), encoding="utf-8")

print(f"Selesai! Disimpan ke {output_path}")


# Untuk memeriksa seluruh isi api.adzuna.com-2026-12-05.json dengan cepat (tanpa membuka ratusan baris JSON manual), jalankan skrip inspeksi singkat ini di terminal:

# python3 -c '
# import json
# from collections import Counter
# from pathlib import Path

# raw = json.loads(Path("data/raw/api.adzuna.com-2026-12-05.json").read_text())

# all_jobs = []
# for kw, payload in raw.items():
#     jobs = payload.get("results", [])
#     total = payload.get("count", 0)
#     print(f"{kw}: {len(jobs)} lowongan (total di Adzuna: {total})")
#     all_jobs.extend(jobs)

# print("\nTotal gabungan (sebelum deduplikasi):", len(all_jobs))
# print("ID unik:", len({j["id"] for j in all_jobs if "id" in j}))

# field_counts = Counter()
# for j in all_jobs:
#     for k, v in j.items():
#         if v not in (None, "", [], {}):
#             field_counts[k] += 1

# print("\nKelengkapan field (dari total", len(all_jobs), "lowongan):")
# for k, c in field_counts.most_common():
#     print(f"  {k:20s}: {c}/{len(all_jobs)}")
# '