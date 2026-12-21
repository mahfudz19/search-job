import json
import random
import re
import time
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup
from curl_cffi import requests
from curl_cffi.const import CurlOpt
from curl_cffi.requests.exceptions import RequestException

DETAIL_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
MIN_GAP_SECONDS = (10.0, 18.0)
RETRY_WAITS = (10, 20, 40)
_last_request_at = 0.0

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"')]+", re.I)
_APPLY_CTX = re.compile(r"apply|application|send|submit|forward|\bcv\b|resume|portfolio|kirim|lamar|daftar", re.I)
_NON_APPLY_CTX = re.compile(r"accommodation|disabilit|privacy|data protection|scam|fraud|phishing|communicate with", re.I)
_IGNORE_URL = re.compile(r"linkedin\.com|licdn\.com|instagram\.com|facebook\.com|twitter\.com|youtube\.com|tiktok\.com|privacy|policy|terms", re.I)


def detect_apply_method(html: str) -> dict:
    """Deteksi cara melamar dari HTML jobPosting LinkedIn (guest).

    apply_type : "easy_apply" (lamar di LinkedIn) | "external" (situs perusahaan) | "unknown"
    apply_method: "email" | "external_url" | "easy_apply" | "external" | "unknown"
                  (kanal eksplisit di deskripsi diprioritaskan atas tombol LinkedIn)
    """
    soup = BeautifulSoup(html, "html.parser")

    # 1) Tombol LinkedIn. Offsite TIDAK memakai button.apply-button, jadi cari lewat
    #    atribut tracking di tombol/modal, bukan lewat class tombol.
    if soup.select_one('[data-tracking-control-name*="apply-link-onsite"]'):
        apply_type = "easy_apply"
    elif soup.select_one('[data-tracking-control-name*="apply-link-offsite"], [data-impression-id*="apply-link-offsite"]'):
        apply_type = "external"
    else:
        apply_type = "unknown"

    # URL tujuan (hanya ada bila LinkedIn menyertakannya; pada guest API biasanya tidak ada)
    external_url = ""
    code = soup.select_one("code#applyUrl")
    if code and apply_type == "external":
        raw = "".join(str(c) for c in code.contents).strip().strip("-<>\" ")
        qs = parse_qs(urlparse(raw).query)
        external_url = unquote(qs["url"][0]) if "url" in qs else raw

    # 2) Deskripsi: email / URL lamaran, dinilai dari konteks sekitar
    el = soup.select_one(".show-more-less-html__markup")
    desc = re.sub(r"[ \t]+", " ", el.get_text("\n", strip=True)) if el else ""

    def ctx(m):
        return desc[max(0, m.start() - 140): m.end() + 140]

    apply_emails, other_emails = [], []
    for m in _EMAIL_RE.finditer(desc):
        e, c = m.group(0).lower(), ctx(m)
        is_apply = _APPLY_CTX.search(c) and not _NON_APPLY_CTX.search(c)
        bucket = apply_emails if is_apply else other_emails
        if e not in bucket:
            bucket.append(e)

    apply_urls = []
    for m in _URL_RE.finditer(desc):
        u = m.group(0).rstrip(".,;")
        if not _IGNORE_URL.search(u) and _APPLY_CTX.search(ctx(m)) and u not in apply_urls:
            apply_urls.append(u)

    if apply_emails:
        method = "email"
    elif apply_urls:
        method = "external_url"
    else:
        method = apply_type

    return {
        "apply_method": method,
        "apply_type": apply_type,
        "external_apply_url": external_url,
        "apply_emails": apply_emails,
        "other_emails": other_emails,
        "apply_urls": apply_urls,
        "requires_login_for_url": apply_type == "external" and not external_url,
    }


def fetch_job_detail_html(job_id: str) -> str | None:
    """Return HTML detail lowongan, "" jika tidak ditemukan (404/non-detail), None jika gagal setelah retry."""
    global _last_request_at
    clean_id = job_id.removeprefix("linkedin:")
    if _last_request_at > 0:
        wait = random.uniform(*MIN_GAP_SECONDS) - (time.time() - _last_request_at)
        if wait > 0:
            time.sleep(wait)

    url = DETAIL_URL.format(job_id=clean_id)
    session = requests.Session(impersonate="safari", curl_options={CurlOpt.IPRESOLVE: 1})

    for attempt in range(len(RETRY_WAITS) + 1):
        _last_request_at = time.time()
        try:
            resp = session.get(url, timeout=30)
            status = resp.status_code
        except RequestException as e:
            print(f"[{clean_id}] Gagal koneksi/timeout (percobaan {attempt + 1}): {e}")
            status = None
        else:
            print(f"[{clean_id}] HTTP {status} | len={len(resp.text)} (percobaan {attempt + 1})")
            if status == 200:
                return resp.text if "description__text" in resp.text else ""
            if status == 404:
                return ""

        retryable = status is None or status == 429 or status >= 500
        if not retryable or attempt == len(RETRY_WAITS):
            break

        delay = RETRY_WAITS[attempt] + random.uniform(0, 5)
        time.sleep(delay)

    return None


def parse_job_detail(html: str, job_id: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    desc_el = soup.select_one(".show-more-less-html__markup")
    description = desc_el.get_text("\n", strip=True) if desc_el else ""

    criteria: dict[str, str] = {}
    for item in soup.select(".description__job-criteria-item"):
        k = item.select_one("h3.description__job-criteria-subheader")
        v = item.select_one("span.description__job-criteria-text")
        if k and v:
            criteria[k.get_text(strip=True)] = v.get_text(strip=True)

    apply = detect_apply_method(html)
    return {
        "id": f"linkedin:{job_id.removeprefix('linkedin:')}",
        "description": description,
        "criteria": criteria,
        "apply_method": apply["apply_method"],
        "apply_type": apply["apply_type"],
        "external_apply_url": apply["external_apply_url"],
        "apply_emails": apply["apply_emails"],
        "apply_urls": apply["apply_urls"],
        "requires_login_for_url": apply["requires_login_for_url"],
        "can_email": bool(apply["apply_emails"]),
        "detail_status": "done" if description else "failed",
    }


def fetch_linkedin_detail(job_id: str) -> dict | None:
    html = fetch_job_detail_html(job_id)
    if html is None:
        return None
    if not html:
        return {"id": f"linkedin:{job_id.removeprefix('linkedin:')}", "detail_status": "failed"}
    return parse_job_detail(html, job_id)

def enrich_dedupe_file(path: Path) -> None:
    """Ambil detail semua lowongan pending di file dedupe (tanpa batas batch), simpan per item."""
    if not path.exists():
        raise SystemExit(
            f"File {path} belum ada. Jalankan dulu:\n"
            "PYTHONPATH=src .venv/bin/python -m get_job.dedupe_jobs"
        )

    jobs: list[dict] = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(jobs, dict):
        jobs = list(jobs.values())

    done = failed = 0
    stopped = False
    tmp_path = path.with_suffix(".json.tmp")

    for job in jobs:
        if job.get("detail_status") != "pending":
            continue
        jid = str(job["id"])
        try:
            detail = fetch_linkedin_detail(jid)
        except Exception as e:
            print(f"[{jid}] error parse: {e}")
            job["detail_status"] = "error"
            failed += 1
        else:
            if detail is None:
                stopped = True
                break
            job.update(detail)
            if detail.get("detail_status") == "done":
                done += 1
            else:
                failed += 1

        tmp_path.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(path)

    remaining = sum(1 for j in jobs if j.get("detail_status") == "pending")
    status = "berhenti sementara (rate limit)" if stopped else "selesai"
    print(f"\n[{status}] Berhasil: {done} | Gagal: {failed} | Sisa pending: {remaining} -> {path}")


if __name__ == "__main__":
    # Jalankan dari root repo: PYTHONPATH=src .venv/bin/python -m get_job.fetch_detail.job_linkedin
    import sys

    if len(sys.argv) > 1 and sys.argv[1].removeprefix("linkedin:").isdigit():
        print(json.dumps(fetch_linkedin_detail(sys.argv[1]), ensure_ascii=False, indent=2))
    else:
        target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".tmp/dedupe") / f"www.linkedin.com-{date.today().isoformat()}.json"
        enrich_dedupe_file(target)