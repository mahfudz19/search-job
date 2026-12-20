from datetime import datetime, timezone

from bson import ObjectId
from pymongo import UpdateOne

from db.db import get_db

_STATUSES = ("new", "approved", "rejected", "applied", "interview", "offer")
_PROJ = {"_id": 0}


def _col():
    return get_db()["user_jobs"]


def _jobs_col():
    return get_db()["jobs"]


def _user_ref(user_id: str) -> ObjectId | str:
    return ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id


def bulk_upsert_user_jobs(user_id: str, jobs: list[dict]) -> dict:
    """Hubungkan lowongan global ke user; status & score tidak ditimpa jika sudah ada."""
    uref = _user_ref(user_id)
    now = datetime.now(timezone.utc)
    ops = [
        UpdateOne(
            {"user_id": uref, "job_id": str(j["id"])},
            {
                "$setOnInsert": {
                    "user_id": uref,
                    "job_id": str(j["id"]),
                    "status": "new",
                    "score": None,
                    "created_at": now,
                },
                "$set": {"updated_at": now},
                "$addToSet": {"matched_keywords": {"$each": j.get("matched_keywords", [])}},
            },
            upsert=True,
        )
        for j in jobs
    ]
    if not ops:
        return {"upserted": 0, "modified": 0}
    res = _col().bulk_write(ops, ordered=False)
    return {"upserted": res.upserted_count, "modified": res.modified_count}


def list_user_jobs(
    user_id: str,
    status: str | None = "new",
    min_score: float | None = None,
    limit: int = 10,
) -> list[dict]:
    q: dict = {"user_id": _user_ref(user_id)}
    if status:
        q["status"] = status
    if min_score is not None:
        q["score"] = {"$gte": float(min_score)}

    rels = list(_col().find(q, _PROJ).sort([("score", -1), ("created_at", -1)]).limit(max(1, min(int(limit), 100))))
    if not rels:
        return []

    job_map = {
        d["id"]: d
        for d in _jobs_col().find({"id": {"$in": [r["job_id"] for r in rels]}}, _PROJ)
    }
    return [
        {**job_map.get(r["job_id"], {}), **r, "user_id": str(r["user_id"]), "id": r["job_id"]}
        for r in rels
        if r["job_id"] in job_map
    ]


def pending_score_job_ids(user_id: str, limit: int = 50) -> list[str]:
    """ID lowongan milik user yang belum punya score namun detail globalnya sudah done."""
    rels = list(_col().find({"user_id": _user_ref(user_id), "score": None}, {"job_id": 1, "_id": 0}).limit(limit * 2))
    if not rels:
        return []
    done = {
        d["id"]
        for d in _jobs_col().find(
            {"id": {"$in": [r["job_id"] for r in rels]}, "detail_status": "done"},
            {"id": 1, "_id": 0},
        )
    }
    return [r["job_id"] for r in rels if r["job_id"] in done][:limit]


def update_user_job_status(user_id: str, job_id: str, status: str) -> bool:
    if status not in _STATUSES:
        raise ValueError(f"status harus salah satu dari {_STATUSES}")
    return _col().update_one(
        {"user_id": _user_ref(user_id), "job_id": job_id},
        {"$set": {"status": status, "updated_at": datetime.now(timezone.utc)}},
    ).matched_count == 1


def update_user_job_score(user_id: str, job_id: str, score: float) -> bool:
    return _col().update_one(
        {"user_id": _user_ref(user_id), "job_id": job_id},
        {"$set": {"score": float(score), "updated_at": datetime.now(timezone.utc)}},
    ).matched_count == 1


def delete_user_job(user_id: str, job_id: str) -> bool:
    return _col().delete_one({"user_id": _user_ref(user_id), "job_id": job_id}).deleted_count == 1