import numpy as np
from sentence_transformers import SentenceTransformer

from db.job import get_jobs_by_ids
from db.profile import get_profile
from db.user_jobs import pending_score_job_ids, update_user_job_score

_MODEL_NAME = "all-MiniLM-L6-v2"
_model: SentenceTransformer | None = None


def _get_model() -> SentenceTransformer:
    global _model
    if _model is None:
        _model = SentenceTransformer(_MODEL_NAME)
    return _model


def profile_to_text(profile: dict) -> str:
    skills = [
        s
        for items in (profile.get("skills") or {}).values()
        if isinstance(items, list)
        for s in items
    ]
    roles = profile.get("best_fit_roles") or []
    return f"Roles: {', '.join(roles)}. Skills: {', '.join(skills)}."


def job_to_text(job: dict) -> str:
    return f"{job.get('title', '')}. {job.get('description', '')}"


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    return float(np.dot(a, b) / denom) if denom else 0.0


def score_user_jobs(user_id: str, job_ids: list[str] | None = None) -> list[dict]:
    """Hitung skor kecocokan untuk lowongan pending user dan simpan ke user_jobs."""
    profile = get_profile(user_id)
    if not profile:
        raise ValueError("Profil CV belum ada. Kirim CV/PDF dulu.")

    ids = job_ids if job_ids is not None else pending_score_job_ids(user_id)
    if not ids:
        return []

    jobs = get_jobs_by_ids(ids)
    if not jobs:
        return []

    model = _get_model()
    profile_emb = model.encode([profile_to_text(profile)], convert_to_numpy=True)[0]
    job_embs = model.encode([job_to_text(j) for j in jobs], convert_to_numpy=True)

    scored = []
    for job, job_emb in zip(jobs, job_embs):
        score = round(cosine_similarity(profile_emb, job_emb), 4)
        update_user_job_score(user_id, job["id"], score)
        scored.append({**job, "score": score})

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored


if __name__ == "__main__":
    import sys
    from get_job.fetch.jobs_linkedin import ID_USER_2

    uid = sys.argv[1] if len(sys.argv) > 1 else ID_USER_2
    for job in score_user_jobs(uid)[:10]:
        print(f"{job['score']:.4f} | {job.get('title')} - {job.get('company')}")