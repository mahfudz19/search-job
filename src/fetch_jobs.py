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

    jobs = raw_results[kw].get("results", [])
    total = raw_results[kw].get("count", 0)
    print(f"[{kw}] -> {len(jobs)} lowongan (total di Adzuna: {total})")

# 3. Simpan respons mentah ke data/raw/YYYY-MM-DD.json
output_path = Path("data/raw") / f"api.adzuna.com-{date.today().isoformat()}.json"
output_path.parent.mkdir(parents=True, exist_ok=True)
output_path.write_text(json.dumps(raw_results, indent=2), encoding="utf-8")

all_jobs = [j for payload in raw_results.values() for j in payload.get("results", [])]
unique_ids = {j["id"] for j in all_jobs if "id" in j}
print(f"\nSelesai! Total: {len(all_jobs)} | ID unik: {len(unique_ids)} -> {output_path}")