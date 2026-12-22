import httpx

from get_job.scraping_client import BASE_URL, _headers


async def trigger_details(user_id: str = "system", limit: int = 10) -> dict:
    async with httpx.AsyncClient(timeout=15) as client:
        res = await client.post(
            f"{BASE_URL}/jobs/details",
            headers=_headers(),
            json={
                "user_id": user_id,
                "limit": limit,
                "app_id": "telegram-bot",
            },
        )
        data = res.json()
        if res.status_code == 409:
            raise RuntimeError(data.get("error", "antrean LinkedIn sedang berjalan"))
        res.raise_for_status()
        return data  # {"run_id": ..., "status": "running"}