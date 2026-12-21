import threading

from api.services import LINKEDIN_LOCK
from db.job import bulk_upsert_jobs, count_pending_details
from db.job_runs import finish_run, start_run
from db.user_jobs import bulk_upsert_user_jobs
from get_job.dedupe_jobs import run_dedupe_linkedin


def _worker(run_id: str, user_id: str, keywords: list[str] | None, location: str) -> None:
    try:
        with LINKEDIN_LOCK:
            saved, added, skipped_dup, skipped_old = run_dedupe_linkedin(
                user_id=user_id, location=location, keywords=keywords,
            )
        job_list = list(saved.values())
        g_res = bulk_upsert_jobs(job_list)
        u_res = bulk_upsert_user_jobs(user_id, job_list)
        finish_run(run_id, "done", {
            "upserted_global": g_res["upserted"],
            "upserted_user": u_res["upserted"],
            "skipped_dup": skipped_dup,
            "skipped_old": skipped_old,
            "pending_details": count_pending_details(),
        })
    except Exception as e:
        finish_run(run_id, "failed", error=str(e))


def trigger_search(body: dict) -> tuple[int, dict]:
    uid = str(body.get("user_id") or "").strip()
    if not uid:
        return 400, {"error": "user_id wajib diisi"}
    if LINKEDIN_LOCK.locked():
        return 409, {"error": "antrean LinkedIn sedang berjalan"}

    kw = body.get("keywords")
    if kw is not None and not isinstance(kw, list):
        return 400, {"error": "keywords harus berupa array string"}

    loc = str(body.get("location") or "").strip()
    app_id = str(body.get("app_id") or "local").strip()
    run_id = start_run(uid, "search", {"keywords": kw, "location": loc}, app_id=app_id)
    threading.Thread(target=_worker, args=(run_id, uid, kw, loc), daemon=True).start()
    return 202, {"run_id": run_id, "status": "running"}