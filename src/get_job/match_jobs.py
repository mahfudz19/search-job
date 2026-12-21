import json
from datetime import date, datetime, timezone
from pathlib import Path
import numpy as np
from sentence_transformers import SentenceTransformer

from db.job import get_jobs_by_ids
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


def score_user_jobs(profile: dict, job_ids: list[str] | None = None) -> list[dict]:
    """Hitung skor kecocokan untuk lowongan pending user dan simpan ke user_jobs."""
    if not profile:
        raise ValueError("Profil CV belum ada. Kirim CV/PDF dulu.")

    if not profile['user_id']:
        raise ValueError("Profil tidak ada user_id")

    user_id = profile['user_id']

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


_PORTFOLIO_PATH = Path(__file__).resolve().parents[3] / "portfolio.json"
def score_dedupe_file(dedupe_path: Path, out_path: Path) -> list[dict]:
    """Hitung skor dari file .tmp/dedupe (validasi semua detail selesai), simpan ke .tmp/user_jobs."""
    if not dedupe_path.exists():
        raise SystemExit(
            f"File {dedupe_path} belum ada. Jalankan dulu:\n"
            "PYTHONPATH=src .venv/bin/python -m get_job.fetch_detail.job_linkedin"
        )

    profile = json.loads(_PORTFOLIO_PATH.read_text(encoding="utf-8"))
    if not profile:
        raise ValueError("Profil CV belum ada. Kirim CV/PDF dulu.")

    if not profile['user_id']:
        raise ValueError("Profil tidak ada user_id")

    user_id = profile['user_id']

    raw_jobs = json.loads(dedupe_path.read_text(encoding="utf-8"))
    jobs: list[dict] = list(raw_jobs.values()) if isinstance(raw_jobs, dict) else raw_jobs
    pending_count = sum(1 for j in jobs if j.get("detail_status") == "pending")
    if pending_count > 0:
        raise SystemExit(
            f"Belum semua detail selesai (sisa pending: {pending_count}). Jalankan dulu:\n"
            "PYTHONPATH=src .venv/bin/python -m get_job.fetch_detail.job_linkedin"
        )

    ready = [j for j in jobs if j.get("detail_status") == "done"]
    if not ready:
        return []

    model = _get_model()
    profile_emb = model.encode([profile_to_text(profile)], convert_to_numpy=True)[0]
    job_embs = model.encode([job_to_text(j) for j in ready], convert_to_numpy=True)

    now = datetime.now(timezone.utc).isoformat()
    results = [
        {
            "job_id": str(job["id"]),
            "user_id": user_id,
            "created_at": now,
            "matched_keywords": job.get("matched_keywords", []),
            "score": round(cosine_similarity(profile_emb, job_emb), 4),
            "status": job.get("status", "new"),
            "updated_at": now,
        }
        for job, job_emb in zip(ready, job_embs)
    ]

    results.sort(key=lambda x: x["score"], reverse=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(out_path)
    return results


if __name__ == "__main__":
    # Jalankan dari root repo: PYTHONPATH=src .venv/bin/python -m get_job.match_jobs
    today = date.today().isoformat()
    dedupe_path = Path(".tmp/dedupe") / f"www.linkedin.com-{today}.json"
    out_path = Path(".tmp/user_jobs") / f"www.linkedin.com-{today}.json"
    scored = score_dedupe_file(dedupe_path, out_path)
    print(f"Selesai scoring {len(scored)} lowongan -> {out_path}")
    for row in scored[:10]:
        print(f"{row['score']:.4f} | {row['job_id']}")