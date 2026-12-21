from urllib.parse import unquote

from db.db import test_connection
from db.job_runs import get_run
from db.user_jobs import list_user_jobs, update_user_job_status


def handle_get(path: str, query: dict) -> tuple[int, dict]:
    if path == "/health":
        if (query.get("db") or [""])[0] == "1":
            try:
                test_connection()
                return 200, {"ok": True, "db": "ok"}
            except Exception as e:
                return 503, {"ok": False, "db": "error", "error": str(e)}
        return 200, {"ok": True}

    if path.startswith("/jobs/runs/"):
        run_id = path.removeprefix("/jobs/runs/").strip()
        if not run_id:
            return 400, {"error": "run_id wajib diisi"}
        doc = get_run(run_id)
        return (200, doc) if doc else (404, {"error": "run not found"})

    if path == "/jobs":
        uid = (query.get("user_id") or [""])[0].strip()
        if not uid:
            return 400, {"error": "user_id wajib diisi"}
        status = (query.get("status") or ["new"])[0].strip() or None
        raw_min = (query.get("min_score") or [""])[0].strip()
        try:
            min_score = float(raw_min) if raw_min else None
            limit = int((query.get("limit") or ["10"])[0])
        except ValueError:
            return 400, {"error": "limit dan min_score harus angka"}
        return 200, {"jobs": list_user_jobs(uid, status=status, min_score=min_score, limit=limit)}

    return 404, {"error": "not found"}


def handle_post(path: str, body: dict) -> tuple[int, dict]:
    if path == "/jobs/search":
        from api.services.search_service import trigger_search
        return trigger_search(body)

    if path == "/jobs/details":
        from api.services.detail_service import trigger_detail
        return trigger_detail(body)

    if path == "/jobs/score":
        from api.services.score_service import run_score
        return run_score(body)

    return 404, {"error": "not found"}


def handle_patch(path: str, body: dict) -> tuple[int, dict]:
    if path.startswith("/jobs/") and path.endswith("/status"):
        job_id = unquote(path[len("/jobs/"):-len("/status")]).strip()
        uid = str(body.get("user_id") or "").strip()
        status = str(body.get("status") or "").strip()
        if not job_id or not uid or not status:
            return 400, {"error": "job_id, user_id, dan status wajib diisi"}
        try:
            ok = update_user_job_status(uid, job_id, status)
        except ValueError as e:
            return 400, {"error": str(e)}
        return (200 if ok else 404), ({"ok": True} if ok else {"error": "job not found"})

    return 404, {"error": "not found"}