import httpx

from get_job.scoring_client import BASE_URL, _headers

_PROFILE_FIELDS = ("headline", "level", "best_fit_roles", "skills", "industries", "experience_years", "location")


class PendingDetailsError(RuntimeError):
    def __init__(self, message: str, remaining_pending: int = 0):
        super().__init__(message)
        self.remaining_pending = remaining_pending


def _clean_profile(profile: dict) -> dict:
    return {k: profile[k] for k in _PROFILE_FIELDS if k in profile and profile[k] is not None}


async def score_jobs(user_id: str, profile: dict) -> dict:
    async with httpx.AsyncClient(timeout=120) as client:
        res = await client.post(
            f"{BASE_URL}/jobs/score",
            headers=_headers(),
            json={
                "user_id": user_id,
                "profile": _clean_profile(profile),
                "app_id": "telegram-bot",
            },
        )
        data = res.json()
        if res.status_code == 409:
            if "remaining_pending" in data:
                raise PendingDetailsError(data.get("error", "masih ada detail pending"), data["remaining_pending"])
            raise RuntimeError(data.get("error", "pengambilan detail lowongan masih berjalan"))
        if res.status_code in (400, 503):
            raise ValueError(data.get("error", f"HTTP {res.status_code}"))
        res.raise_for_status()
        return data  # {"run_id": ..., "count": ..., "top": [...]}