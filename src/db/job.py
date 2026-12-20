from datetime import date, datetime, timezone

from pymongo import UpdateOne

from db.db import get_db

_PROJ = {"_id": 0}
_SEEN_FIELDS = ("id", "source", "title", "company", "location", "title_key", "company_key", "created", "apply_url")
_DETAIL_FIELDS = (
    "description", "criteria", "detail_status",
    "apply_method", "apply_type", "external_apply_url",
    "apply_emails", "apply_urls", "requires_login_for_url", "can_email",
)


def _col():
    return get_db()["jobs"]

def _to_dt(val) -> datetime | None:
    if isinstance(val, datetime):
        return val
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(str(val).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None

# ---------- CREATE ----------
def bulk_upsert_jobs(jobs: list[dict]) -> dict:
    """Simpan lowongan global dengan $setOnInsert agar data & detail Stage 2 tidak ditimpa ulang."""
    now = datetime.now(timezone.utc)
    ops = [
        UpdateOne(
            {"id": str(j["id"])},
            {
                "$setOnInsert": {
                    **{k: j[k] for k in _SEEN_FIELDS if k in j},
                    "id": str(j["id"]),
                    "created": _to_dt(j.get("created")),
                    "first_seen": _to_dt(j.get("first_seen")) or now,
                    "detail_status": j.get("detail_status", "pending"),
                    "apply_type": j.get("apply_type", "unknown"),
                    "apply_method": j.get("apply_method", "unknown"),
                },
                **(
                    {"$addToSet": {"also_posted": {"$each": j["also_posted"]}}}
                    if j.get("also_posted")
                    else {}
                ),
            },
            upsert=True,
        )
        for j in jobs
    ]
    if not ops:
        return {"upserted": 0, "modified": 0}
    res = _col().bulk_write(ops, ordered=False)
    return {"upserted": res.upserted_count, "modified": res.modified_count}


def upsert_job(job: dict) -> dict:
    return bulk_upsert_jobs([job])


# ---------- READ ----------
def get_job(job_id: str) -> dict | None:
    return _col().find_one({"id": job_id}, _PROJ)


def get_jobs_by_ids(job_ids: list[str]) -> list[dict]:
    return list(_col().find({"id": {"$in": job_ids}}, _PROJ))


def existing_ids(job_ids: list[str]) -> set[str]:
    return {d["id"] for d in _col().find({"id": {"$in": job_ids}}, {"id": 1, "_id": 0})}


def list_jobs(status: str | None = "new", min_score: float | None = None, limit: int = 10) -> list[dict]:
    q: dict = {}
    if status:
        q["status"] = status
    if min_score is not None:
        q["score"] = {"$gte": float(min_score)}
    return list(_col().find(q, _PROJ).sort("score", -1).limit(max(1, min(int(limit), 100))))


def pending_detail_ids(limit: int = 10) -> list[str]:
    cur = _col().find({"detail_status": "pending"}, {"id": 1, "_id": 0}).sort("first_seen", 1).limit(limit)
    return [d["id"] for d in cur]


def count_pending_details() -> int:
    return _col().count_documents({"detail_status": "pending"})


def count_jobs(status: str | None = None) -> int:
    return _col().count_documents({"status": status} if status else {})


# ---------- UPDATE ----------
def update_job_detail(job_id: str, fields: dict) -> bool:
    allowed = {k: v for k, v in fields.items() if k in _DETAIL_FIELDS}
    if not allowed:
        return False
    return _col().update_one({"id": job_id}, {"$set": allowed}).matched_count == 1


# ---------- DELETE ----------
def delete_job(job_id: str) -> bool:
    return _col().delete_one({"id": job_id}).deleted_count == 1


def delete_jobs(job_ids: list[str]) -> int:
    return _col().delete_many({"id": {"$in": job_ids}}).deleted_count