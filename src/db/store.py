from db.db import get_db


def get_profile():
    return get_db()["profile"].find_one({"_id": "current"})


def get_jobs(status="new", min_score=0.0, limit=10):
    cursor = (get_db()["jobs"]
              .find({"status": status, "score": {"$gte": min_score}})
              .sort("score", -1)
              .limit(limit))
    return list(cursor)


def set_job_status(job_id: str, status: str) -> bool:
    result = get_db()["jobs"].update_one({"id": job_id}, {"$set": {"status": status}})
    return result.matched_count == 1