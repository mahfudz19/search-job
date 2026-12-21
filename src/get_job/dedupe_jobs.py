import re
import json
from pathlib import Path
from datetime import date, datetime

MAX_AGE_DAYS = 60
ID_USER_1 = '6b20b3a89e8b29456a048725'
ID_USER_2 = '6b20b3f89e8b29456a048726'

def normalize_desc(text: str | None) -> str:
    clean = re.sub(r"[^a-z0-9\s]", "", (text or "").lower())
    return " ".join(clean.split())[:120]


def normalize_key(title: str | None, company: str | None) -> str:
    clean_title = re.sub(r"[^a-z0-9\s]", "", (title or "").lower())
    clean_company = re.sub(r"[^a-z0-9\s]", "", (company or "").lower())
    return f"{' '.join(clean_title.split())}|{' '.join(clean_company.split())}"


def _tc_key(job: dict) -> str:
    return "|".join(_norm_part(job.get(k)) for k in ("title", "company", "location"))


def _norm_part(text: str | None) -> str:
    return " ".join(re.sub(r"[^a-z0-9\s]", "", (text or "").lower()).split())


def clean_description(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"\bJ-\d+-[A-Za-z0-9]+\b", "", text)
    text = re.sub(r"Unlock job insights.*", "", text, flags=re.IGNORECASE)
    return " ".join(text.split())


def is_older_than(created: str | None, max_days: int = MAX_AGE_DAYS) -> bool:
    if not created:
        return False
    created_date = datetime.fromisoformat(created.replace("Z", "+00:00")).date()
    return (date.today() - created_date).days > max_days


def load_jobs(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_jobs(path: Path, jobs: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(jobs, indent=2), encoding="utf-8")


def merge_duplicate(
    existing_job: dict,
    job: dict,
    job_id: str,
    existing_id: str,
    keyword: str,
) -> None:
    if keyword not in existing_job["matched_keywords"]:
        existing_job["matched_keywords"].append(keyword)
    if existing_id != job_id:
        posts = existing_job.setdefault("also_posted", [])
        if not any(p["id"] == job_id for p in posts):
            posts.append({
                "id": job_id,
                "company": job.get("company", {}).get("display_name"),
                "redirect_url": job.get("redirect_url"),
            })


def build_job_record(job: dict, job_id: str, keyword: str, desc_clean: str) -> dict:
    return {
        "id": job_id,
        "title": job.get("title"),
        "company": job.get("company", {}).get("display_name"),
        "location": job.get("location", {}).get("display_name"),
        "category": job.get("category", {}).get("label"),
        "description": desc_clean,
        "salary_min": job.get("salary_min"),
        "salary_max": job.get("salary_max"),
        "contract_type": job.get("contract_type"),
        "contract_time": job.get("contract_time"),
        "created": job.get("created"),
        "redirect_url": job.get("redirect_url"),
        "matched_keywords": [keyword],
        "first_seen": date.today().isoformat(),
        "status": "new",  # "new", "applied", "interview", "offer", "rejected"
    }


def dedupe_jobs(raw: dict, saved_jobs: dict) -> tuple[int, int, int]:
    added = 0
    skipped_dup = 0
    skipped_old = 0

    seen_descs: dict[str, str] = {
        normalize_desc(j.get("description")): jid
        for jid, j in saved_jobs.items()
        if j.get("description")
    }

    for keyword, payload in raw.items():
        for job in payload.get("results", []):
            job_id = str(job["id"])
            desc_clean = clean_description(job.get("description"))
            desc_key = normalize_desc(desc_clean)

            existing_id = (
                job_id if job_id in saved_jobs
                else seen_descs.get(desc_key) if desc_key else None
            )

            if existing_id:
                merge_duplicate(saved_jobs[existing_id], job, job_id, existing_id, keyword)
                skipped_dup += 1
                continue

            if is_older_than(job.get("created")):
                skipped_old += 1
                continue

            saved_jobs[job_id] = build_job_record(job, job_id, keyword, desc_clean)
            if desc_key:
                seen_descs[desc_key] = job_id
            added += 1

    return added, skipped_dup, skipped_old


def dedupe_linkedin_jobs(
    raw: dict[str, list[dict]],
    saved_jobs: dict[str, dict] | None = None,
) -> tuple[dict[str, dict], int, int, int]:
    """Dedupe output jobs_linkedin ({kw|loc: [job, ...]}) berdasar id, lalu title+company+location."""
    saved = saved_jobs if saved_jobs is not None else {}
    seen_title_co: dict[str, str] = {
        _tc_key(j): jid
        for jid, j in saved.items()
        if j.get("title")
    }

    added = skipped_dup = skipped_old = 0
    for cache_key, jobs in raw.items():
        kw = cache_key.split("|", 1)[0]
        for job in jobs:
            job_id = str(job["id"])
            t_key = _norm_part(job.get("title"))
            c_key = _norm_part(job.get("company"))
            tc_key = _tc_key(job)

            existing_id = (
                job_id if job_id in saved
                else seen_title_co.get(tc_key) if t_key else None
            )
            if existing_id:
                ex = saved[existing_id]
                if kw not in ex["matched_keywords"]:
                    ex["matched_keywords"].append(kw)
                if existing_id != job_id:
                    posts = ex.setdefault("also_posted", [])
                    if not any(p["id"] == job_id for p in posts):
                        posts.append({
                            "id": job_id,
                            "company": job.get("company"),
                            "apply_url": job.get("apply_url"),
                        })
                skipped_dup += 1
                continue

            if is_older_than(job.get("created")):
                skipped_old += 1
                continue

            saved[job_id] = {
                "id": job_id,
                "source": job.get("source", "linkedin"),
                "title": job.get("title", ""),
                "company": job.get("company", ""),
                "location": job.get("location", ""),
                "title_key": t_key,
                "company_key": c_key,
                "created": job.get("created", ""),
                "apply_url": job.get("apply_url", ""),
                "apply_type": job.get("apply_type", "external"),
                "detail_status": job.get("detail_status", "pending"),
                "matched_keywords": [kw],
                "first_seen": date.today().isoformat(),
                "status": "new",
            }
            if t_key:
                seen_title_co[tc_key] = job_id
            added += 1

    return saved, added, skipped_dup, skipped_old


def run_dedupe() -> None:
    from get_job.fetch.jobs_adzuna import fetch_jobs_adzuna

    raw_path = fetch_jobs_adzuna()
    out_path = Path(".tmp/dedupe") / f"api.adzuna.com-{date.today().isoformat()}.json"

    saved_jobs = load_jobs(out_path)
    raw = load_jobs(raw_path)
    added, skipped_dup, skipped_old = dedupe_jobs(raw, saved_jobs)
    save_jobs(out_path, saved_jobs)
    print(f"Baru: {added} | Duplikat: {skipped_dup} | Terlalu lama: {skipped_old} | Total: {len(saved_jobs)}")

    return out_path


def run_dedupe_linkedin(
    user_id: str = ID_USER_2,
    location: str = "",
    raw: dict[str, list[dict]] | None = None,
    saved_jobs: dict[str, dict] | None = None,
) -> dict[str, dict]:
    """Ambil langsung hasil jobs_linkedin() (tanpa baca file .json) lalu dedupe."""
    from get_job.fetch.jobs_linkedin import jobs_linkedin
    
    if raw is None:
        raw = jobs_linkedin(user_id, location=location)

    return dedupe_linkedin_jobs(raw, saved_jobs)


if __name__ == "__main__":
    # Jalankan dari root repo: PYTHONPATH=src .venv/bin/python -m get_job.dedupe_jobs
    path = Path(".tmp/raw") / f"www.linkedin.com-{date.today().isoformat()}.json"
    raw = load_jobs(path)
    if not raw:
        raise SystemExit("File raw hari ini belum ada. Jalankan dulu:\nPYTHONPATH=src .venv/bin/python -m get_job.fetch.jobs_linkedin")

    out_path = Path(".tmp/dedupe") / f"www.linkedin.com-{date.today().isoformat()}.json"
    existing = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else []
    saved_jobs = {j["id"]: j for j in existing} if isinstance(existing, list) else existing

    saved, added, skipped_dup, skipped_old = run_dedupe_linkedin(raw=raw, saved_jobs=saved_jobs)
    save_jobs(out_path, list(saved.values()))
    print(f"Baru: {added} | Duplikat: {skipped_dup} | Terlalu lama: {skipped_old} | Total: {len(saved)}")
