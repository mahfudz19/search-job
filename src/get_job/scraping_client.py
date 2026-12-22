import asyncio
import os
import httpx

BASE_URL = os.environ.get("GET_JOB_API_URL", "http://localhost:1001").rstrip("/")
API_KEY = os.environ.get("GET_JOB_API_KEY", "")


def _headers() -> dict[str, str]:
    return {"X-Api-Key": API_KEY} if API_KEY else {}


async def trigger_search(user_id: str, keywords: list[str], location: str = "") -> dict:
    async with httpx.AsyncClient(timeout=15) as client:
        res = await client.post(
            f"{BASE_URL}/jobs/search",
            headers=_headers(),
            json={
                "user_id": user_id,
                "keywords": keywords,
                "location": location,
                "app_id": "telegram-bot",
            },
        )
        data = res.json()
        if res.status_code == 409:
            raise RuntimeError(data.get("error", "antrean LinkedIn sedang berjalan"))
        res.raise_for_status()
        return data  # {"run_id": ..., "status": "running"}


async def get_run(run_id: str) -> dict:
    async with httpx.AsyncClient(timeout=15) as client:
        res = await client.get(f"{BASE_URL}/jobs/runs/{run_id}", headers=_headers())
        res.raise_for_status()
        return res.json()


async def wait_run(run_id: str, interval: float = 2.5, timeout: float = 180.0) -> dict:
    elapsed = 0.0
    while elapsed < timeout:
        run = await get_run(run_id)
        if run.get("status") != "running":
            return run
        await asyncio.sleep(interval)
        elapsed += interval
    raise TimeoutError(f"run {run_id} melebihi batas waktu {timeout}s")