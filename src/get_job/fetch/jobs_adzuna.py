import json
import os
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from dotenv import load_dotenv

load_dotenv()

_PORTFOLIO_PATH = Path(__file__).resolve().parents[3] / "portfolio.json"


def fetch_jobs_adzuna():
    app_id = os.getenv('ADZUNA_APP_ID')
    app_key = os.getenv('ADZUNA_APP_KEY')
    if not app_id or not app_key:
        raise ValueError("ADZUNA_APP_ID dan ADZUNA_APP_KEY harus diisi di .env")

    # 1. Baca search_keywords dari database
    try:
        profile = json.loads(_PORTFOLIO_PATH.read_text(encoding="utf-8"))
    except ConnectionError as e:
        raise SystemExit(f"Gagal terhubung ke database: {e}") from e
    if not profile or not profile.get("search_keywords"):
        raise ValueError("Profile 'current' tidak ditemukan atau 'search_keywords' kosong di database")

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

        try:
            with urlopen(url, timeout=15) as resp:
                raw_results[kw] = json.loads(resp.read().decode("utf-8"))
        except HTTPError as e:
            print(f"[{kw}] Gagal HTTP {e.code}: {e.reason}")
            continue
        except (URLError, TimeoutError) as e:
            print(f"[{kw}] Gagal koneksi/timeout: {e}")
            continue
        except json.JSONDecodeError as e:
            print(f"[{kw}] Respons API bukan JSON valid: {e}")
            continue

        jobs = raw_results[kw].get("results", [])
        total = raw_results[kw].get("count", 0)
        print(f"[{kw}] -> {len(jobs)} lowongan (total di Adzuna: {total})")

    # 3. Simpan respons mentah ke data/raw/YYYY-MM-DD.json
    output_path = Path(".tmp/raw") / f"api.adzuna.com-{date.today().isoformat()}.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(raw_results, indent=2), encoding="utf-8")

    all_jobs = [j for payload in raw_results.values() for j in payload.get("results", [])]
    unique_ids = {j["id"] for j in all_jobs if "id" in j}
    print(f"\nSelesai! Total: {len(all_jobs)} | ID unik: {len(unique_ids)} -> {output_path}")

    return output_path

if __name__ == "__main__":
    fetch_jobs_adzuna()