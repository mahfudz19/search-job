import re
import json
from pathlib import Path
from datetime import date, datetime

MAX_AGE_DAYS = 60
raw_path = Path("data/raw/api.adzuna.com-2026-12-06.json")
out_path = Path("data/jobs.json")

def normalize_desc(text: str | None) -> str:
    clean = re.sub(r"[^a-z0-9\s]", "", (text or "").lower())
    return " ".join(clean.split())[:120]

def normalize_key(title: str | None, company: str | None) -> str:
    clean_title = re.sub(r"[^a-z0-9\s]", "", (title or "").lower())
    clean_company = re.sub(r"[^a-z0-9\s]", "", (company or "").lower())
    return f"{' '.join(clean_title.split())}|{' '.join(clean_company.split())}"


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

# 1. Muat lowongan yang sudah pernah tersimpan (jika ada)
if out_path.exists():
    saved_jobs: dict[str, str] = json.loads(out_path.read_text(encoding="utf-8"))
else: 
    saved_jobs = {}

raw = json.loads(raw_path.read_text(encoding="utf-8"))

added = 0
skipped_dup = 0
skipped_old = 0


seen_descs: dict[str, str] = {
    normalize_desc(j.get("description")): jid
    for jid, j in saved_jobs.items()
    if j.get("description")
}

# 2. Loop semua kata kunci dan lowongannya
for keyword, payload in raw.items():
    for job in payload.get("results", []):
        job_id = str(job["id"])
        title = job.get("title")
        company = job.get("company", {}).get("display_name")
        desc_clean = clean_description(job.get("description"))
        desc_key = normalize_desc(desc_clean)

        existing_id = (
            job_id if job_id in saved_jobs
            else seen_descs.get(desc_key) if desc_key else None
        )

        if existing_id:
            if keyword not in saved_jobs[existing_id]["matched_keywords"]:
                saved_jobs[existing_id]["matched_keywords"].append(keyword)
            if existing_id != job_id:
                posts = saved_jobs[existing_id].setdefault("also_posted", [])
                if not any(p["id"] == job_id for p in posts):
                    posts.append({
                        "id": job_id,
                        "company": company,
                        "redirect_url": job.get("redirect_url"),
                    })
            skipped_dup += 1
            continue

        if is_older_than(job.get("created")):
            skipped_old += 1
            continue

        # Simpan hanya field yang kita butuhkan
        saved_jobs[job_id] = {
            "id": job_id,
            "title": job.get("title"),
            "company": job.get("company", {}).get("display_name"),
            "location": job.get("location", {}).get("display_name"),
            "category": job.get("category", {}).get("label"),
            "description": clean_description(job.get("description")),
            "salary_min": job.get("salary_min"),
            "salary_max": job.get("salary_max"),
            "contract_type": job.get("contract_type"),
            "contract_time": job.get("contract_time"),
            "created": job.get("created"),
            "redirect_url": job.get("redirect_url"),
            "matched_keywords": [keyword],
            "first_seen": date.today().isoformat(),
            "status": "new", # "new", "applied", "interview", "offer", "rejected"
        }
        if desc_key:
            seen_descs[desc_key] = job_id
        added += 1

# 3. Simpan kembali ke data/jobs.json
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text(json.dumps(saved_jobs, indent=2), encoding="utf-8")

print(f"Baru: {added} | Duplikat: {skipped_dup} | Terlalu lama: {skipped_old} | Total: {len(saved_jobs)}")