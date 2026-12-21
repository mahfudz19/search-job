import logging
import random
import threading
import time

from api.services import LINKEDIN_LOCK
from db.job import count_pending_details, pending_detail_ids, update_job_detail
from db.job_runs import finish_run, start_run
from get_job.fetch_detail.job_linkedin import fetch_linkedin_detail

log = logging.getLogger(__name__)
_MAX_LIMIT = 25
_START_GAP = (10.0, 18.0)


def _fetch_detail_batch(limit: int) -> tuple[int, int, bool]:
    """Fetch detail pending secara serial, simpan per item. Return (done, failed, stopped)."""
    ids = pending_detail_ids(limit=limit)
    done = failed = 0
    stopped = False

    for i, jid in enumerate(ids):
        if i == 0:
            time.sleep(random.uniform(*_START_GAP))
        try:
            detail = fetch_linkedin_detail(jid)
        except Exception as e:
            log.warning("error parse detail %s: %s", jid, e)
            update_job_detail(jid, {"detail_status": "error"})
            failed += 1
            continue

        if detail is None:
            stopped = True
            break

        update_job_detail(jid, detail)
        if detail.get("detail_status") == "done":
            done += 1
        else:
            failed += 1

    return done, failed, stopped


def _worker(run_id: str, limit: int) -> None:
    try:
        with LINKEDIN_LOCK:
            done, failed, stopped = _fetch_detail_batch(limit)
        finish_run(run_id, "partial" if stopped else "done", {
            "done": done,
            "failed": failed,
            "stopped": stopped,
            "remaining_pending": count_pending_details(),
        })
    except Exception as e:
        log.exception("gagal batch detail %s: %s", run_id, e)
        finish_run(run_id, "failed", error=str(e))


def trigger_detail(body: dict) -> tuple[int, dict]:
    if LINKEDIN_LOCK.locked():
        return 409, {"error": "antrean LinkedIn sedang berjalan"}

    uid = str(body.get("user_id") or "system").strip()
    app_id = str(body.get("app_id") or "local").strip()
    try:
        limit = max(1, min(int(body.get("limit") or 10), _MAX_LIMIT))
    except (TypeError, ValueError):
        return 400, {"error": "limit harus angka"}

    run_id = start_run(uid, "detail", {"limit": limit}, app_id=app_id)
    threading.Thread(target=_worker, args=(run_id, limit), daemon=True).start()
    return 202, {"run_id": run_id, "status": "running"}