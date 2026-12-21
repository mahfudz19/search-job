import secrets
from datetime import datetime, timezone

from db.db import get_db

_PROJ = {"_id": 0}


def _col():
    return get_db()["job_runs"]


def start_run(user_id: str, stage: str, params: dict | None = None, app_id: str = "local") -> str:
    now = datetime.now(timezone.utc)
    run_id = f"run_{now:%Y%m%d_%H%M%S}_{secrets.token_hex(3)}"
    _col().insert_one({
        "run_id": run_id,
        "app_id": app_id,
        "user_id": str(user_id).strip(),
        "stage": stage,
        "status": "running",
        "params": params or {},
        "result": None,
        "error": None,
        "created_at": now,
        "finished_at": None,
    })
    return run_id


def finish_run(run_id: str, status: str = "done", result: dict | None = None, error: str | None = None) -> bool:
    return _col().update_one(
        {"run_id": run_id},
        {"$set": {"status": status, "result": result, "error": error, "finished_at": datetime.now(timezone.utc)}},
    ).matched_count == 1


def get_run(run_id: str) -> dict | None:
    return _col().find_one({"run_id": run_id}, _PROJ)


def has_running_stage(stage: str) -> bool:
    return _col().count_documents({"stage": stage, "status": "running"}, limit=1) > 0