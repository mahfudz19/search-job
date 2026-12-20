import json
import random
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlencode
from curl_cffi.const import CurlOpt

from bs4 import BeautifulSoup
from curl_cffi import requests
from curl_cffi.requests.exceptions import RequestException

from db.profile import list_profiles, get_profile
from db.users import get_user 


ID_USER_1 = '6b20b3a89e8b29456a048725'
ID_USER_2 = '6b20b3f89e8b29456a048726'


SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"

def get_user_keywords(user_id: str) -> tuple[list[str], str]:
    user = get_user(user_id)
    if not user or user.get("status") != "approved":
        return [], ""

    profile = get_profile(user["_id"])
    if not profile:
        return [], ""

    keywords = [kw.strip() for kw in (profile.get("search_keywords") or []) if kw.strip()]
    raw_loc = (profile.get("location") or "Indonesia").strip()
    location = raw_loc.split(",")[-1].strip() or "Indonesia"
    return keywords, location


MIN_GAP_SECONDS = (10.0, 18.0)
RETRY_WAITS = (10, 20, 40)
_last_request_at = 0.0


def fetch_linkedin(keyword: str, location: str = "Indonesia") -> str | None:
    """Return HTML kartu lowongan, "" jika 0 hasil, None jika gagal setelah retry.

    Aturan pemanggilan:
      - Panggil serial, satu keyword per request. Jangan paralel.
      - Jika None, hentikan loop. Jangan retry lagi di luar fungsi ini.
    """
    global _last_request_at
    if _last_request_at > 0:
        wait = random.uniform(*MIN_GAP_SECONDS) - (time.time() - _last_request_at)
        if wait > 0:
            time.sleep(wait)

    params = urlencode({
        "keywords": keyword,
        "location": location,
        "f_TPR": "r86400",
        "sortBy": "DD",
        "start": 0,
    })
    url = f"{SEARCH_URL}?{params}"

    # Paksa IPv4: kuota IPv6 di jaringan ini sering kena 429 (curl -6 = 429, curl -4 = 200).
    session = requests.Session(impersonate="safari", curl_options={CurlOpt.IPRESOLVE: 1})

    for attempt in range(len(RETRY_WAITS) + 1):
        _last_request_at = time.time()

        try:
            resp = session.get(url, timeout=30)
            status = resp.status_code
        except RequestException as e:
            print(f"[{keyword}] Gagal koneksi/timeout (percobaan {attempt + 1}): {e}")
            status = None
        else:
            print(f"[{keyword}] HTTP {status} | len={len(resp.text)} (percobaan {attempt + 1})")
            if status == 200:
                return resp.text if "job-search-card" in resp.text else ""

        retryable = status is None or status == 429 or status >= 500
        if not retryable or attempt == len(RETRY_WAITS):
            break

        delay = RETRY_WAITS[attempt] + random.uniform(0, 5)
        print(f"[{keyword}] retry dalam {delay:.0f} dtk...")
        time.sleep(delay)

    print(f"[{keyword}] gagal setelah {len(RETRY_WAITS)} retry.")
    return None


def _text(el) -> str:
    return el.get_text(strip=True) if el else ""

def parse_jobs_json(html: str) -> str:
    """HTML hasil fetch_linkedin -> JSON string berisi list lowongan."""
    soup = BeautifulSoup(html, "html.parser")
    jobs = []
    for card in soup.select(".job-search-card"):
        job_id = card.get("data-entity-urn", "").rsplit(":", 1)[-1]
        if not job_id.isdigit():
            continue
        # Pada sebagian kartu, pembungkusnya sendiri adalah <a>.
        link = card if card.name == "a" else card.select_one("a.base-card__full-link")
        time_el = card.select_one("time[datetime]")
        jobs.append({
            "id": f"linkedin:{job_id}",
            "source": "linkedin",
            "title": _text(card.select_one("h3.base-search-card__title")),
            "company": _text(card.select_one("h4.base-search-card__subtitle")),
            "location": _text(card.select_one("span.job-search-card__location")),
            "created": time_el.get("datetime", "") if time_el else "",
            "apply_url": (link.get("href", "") or "").split("?")[0] if link else "",
            # Label "Lamar Sekarang" hanya muncul untuk Easy Apply. Selainnya dianggap external.
            "apply_type": "easy_apply" if card.select_one(".job-search-card__easy-apply-label") else "external",
            "detail_status": "pending",
        })
    return json.dumps(jobs, ensure_ascii=False, indent=2)


RAW_DIR = Path(".tmp/raw")
MAX_PER_RUN = 6


def jobs_linkedin(
    user_id: str,
    location: str = "",
    skip_keys: set[str] | tuple[str, ...] = (),
) -> dict[str, list[dict]]:
    """Fetch kartu lowongan LinkedIn per keyword. Return dict {cache_key: [job, ...]} tanpa tulis ke disk."""
    keywords, user_location = get_user_keywords(user_id)
    if not keywords:
        raise ValueError("Keywords kosong atau user belum approved.")

    loc = (location or user_location).strip() or "Indonesia"
    results: dict[str, list[dict]] = {}
    stopped = False

    for kw in keywords:
        cache_key = f"{kw.lower()}|{loc.lower()}"
        if cache_key in skip_keys or cache_key in results:
            continue
        if len(results) >= MAX_PER_RUN:
            print(f"Batas {MAX_PER_RUN} keyword/run tercapai, sisanya di run berikutnya.")
            break

        html = fetch_linkedin(kw, loc)
        if html is None:
            stopped = True
            break

        jobs = json.loads(parse_jobs_json(html))
        results[cache_key] = jobs
        print(f"[{kw}] {len(jobs)} lowongan")

    total = sum(len(v) for v in results.values())
    unique = len({j["id"] for v in results.values() for j in v})
    status = "sebagian (dibatasi/cooldown)" if stopped else "selesai"
    print(f"\n[{status}] {len(results)}/{len(keywords)} keyword baru | Total: {total} | ID unik: {unique}")
    return results


if __name__ == "__main__":
    # Jalankan dari root repo: PYTHONPATH=src .venv/bin/python -m get_job.fetch.jobs_linkedin
    raw_dir = Path(".tmp/raw")
    raw_dir.mkdir(parents=True, exist_ok=True)
    out_path = raw_dir / f"www.linkedin.com-{date.today().isoformat()}.json"

    cached: dict[str, list[dict]] = (
        json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    )
    new_results = jobs_linkedin(ID_USER_2, skip_keys=set(cached))
    if new_results:
        cached.update(new_results)
        tmp_path = out_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(out_path)
        print(f"Disimpan ke {out_path}")