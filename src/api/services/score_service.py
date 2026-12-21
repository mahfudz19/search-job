import logging

from api.services import LINKEDIN_LOCK
from db.job import count_pending_details
from db.job_runs import finish_run, start_run
from db.user_jobs import pending_score_job_ids

log = logging.getLogger(__name__)


def _validate_profile(body: dict) -> tuple[str, dict] | tuple[None, tuple[int, dict]]:
    profile = body.get("profile")
    if not isinstance(profile, dict):
        return None, (400, {"error": "profile wajib berupa object JSON"})

    uid = str(body.get("user_id") or profile.get("user_id") or "").strip()
    if not uid:
        return None, (400, {"error": "user_id wajib diisi"})

    roles = profile.get("best_fit_roles")
    skills = profile.get("skills")
    if roles is not None and not isinstance(roles, list):
        return None, (400, {"error": "profile.best_fit_roles harus berupa array string"})
    if skills is not None and not isinstance(skills, dict):
        return None, (400, {"error": "profile.skills harus berupa object {kategori: [skill]}"})

    has_skills = any(isinstance(v, list) and len(v) > 0 for v in (skills or {}).values())
    if not (roles or has_skills):
        return None, (400, {"error": "profile minimal harus memiliki best_fit_roles atau skills"})

    return uid, {**profile, "user_id": uid}


def run_score(body: dict) -> tuple[int, dict]:
    if LINKEDIN_LOCK.locked():
        return 409, {"error": "pengambilan detail lowongan masih berjalan"}

    uid, data = _validate_profile(body)
    if uid is None:
        return data  # tuple (status_code, error_dict)

    pending = count_pending_details()
    if pending > 0:
        return 409, {"error": "masih ada detail lowongan yang pending", "remaining_pending": pending}

    ready_ids = pending_score_job_ids(uid)
    if not ready_ids:
        return 200, {"run_id": None, "count": 0, "top": []}

    app_id = str(body.get("app_id") or "local").strip()
    run_id = start_run(uid, "score", {"job_count": len(ready_ids)}, app_id=app_id)
    try:
        from get_job.match_jobs import score_user_jobs

        scored = score_user_jobs(data, job_ids=ready_ids)
        top = [
            {
                "id": j["id"],
                "title": j.get("title"),
                "company": j.get("company"),
                "apply_method": j.get("apply_method"),
                "score": j["score"],
            }
            for j in scored[:10]
        ]
        finish_run(run_id, "done", {"count": len(scored)})
        return 200, {"run_id": run_id, "count": len(scored), "top": top}
    except ModuleNotFoundError as e:
        finish_run(run_id, "failed", error=str(e))
        return 503, {"error": "library ML (sentence-transformers) belum terpasang"}
    except ValueError as e:
        finish_run(run_id, "failed", error=str(e))
        return 400, {"error": str(e)}
    except Exception as e:
        log.exception("gagal scoring %s: %s", run_id, e)
        finish_run(run_id, "failed", error=str(e))
        return 500, {"error": str(e)}