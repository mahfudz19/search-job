import json
from pathlib import Path

import numpy as np
from sentence_transformers import SentenceTransformer
from pymongo import UpdateOne
from pymongo.errors import BulkWriteError
from db.db import get_db

from get_job.dedupe_jobs import run_dedupe

# 1. Baca input dari langkah sebelumnya
def load_data():
    try:
        profile = get_db()["profile"].find_one({"_id": "current"})
    except ConnectionError as e:
        raise SystemExit(f"Gagal terhubung ke database: {e}") from e
    if not profile or not profile.get("search_keywords"):
        raise ValueError("Profile 'current' tidak ditemukan atau 'search_keywords' kosong di database")

    try:
        jobs_path = run_dedupe()
        jobs_data = json.loads(jobs_path.read_text(encoding="utf-8"))
    except (ValueError, OSError, json.JSONDecodeError) as e:
        raise SystemExit(f"Gagal memuat/dedupe lowongan: {e}") from e
    
    jobs = list(jobs_data.values()) if isinstance(jobs_data, dict) else jobs_data
    return profile, jobs


# 2. Ubah data profil & lowongan menjadi teks
def profile_to_text(profile: dict) -> str:
    skills = []
    for items in profile.get("skills", {}).values():
        if isinstance(items, list):
            skills.extend(items)
    roles = profile.get("best_fit_roles", [])
    return f"Roles: {', '.join(roles)}. Skills: {', '.join(skills)}."


def job_to_text(job: dict) -> str:
    return f"{job.get('title', '')}. {job.get('description', '')}"


# 3. Ubah teks menjadi embedding (vektor angka)
def get_embeddings(texts: list[str], model: SentenceTransformer) -> np.ndarray:
    return model.encode(texts, convert_to_numpy=True)


# 4. Hitung cosine similarity antara dua vektor
def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    return float(np.dot(a, b) / denom) if denom else 0.0


# 5. Beri skor, urutkan dari tertinggi, dan simpan ke data/scored.json
def score_and_save(profile_emb: np.ndarray, job_embs: np.ndarray, jobs: list[dict]):
    scored = []
    for job, job_emb in zip(jobs, job_embs):
        score = float(cosine_similarity(profile_emb, job_emb))
        scored.append({**job, "score": round(score, 4)})

    scored.sort(key=lambda x: x["score"], reverse=True)

    if scored:
        ops = []
        for job in scored:
            doc = {k: v for k, v in job.items()
                if k not in ("status", "first_seen", "matched_keywords", "also_posted")}
            ops.append(UpdateOne(
                {"id": job["id"]},
                {
                    "$set": doc,
                    "$setOnInsert": {"status": "new", "first_seen": job["first_seen"]},
                    "$addToSet": {"matched_keywords": {"$each": job.get("matched_keywords", [])}},
                },
                upsert=True,
            ))
        try:
            get_db()["jobs"].bulk_write(ops, ordered=False)
        except BulkWriteError as e:
            errors = e.details.get("writeErrors", [])
            raise SystemExit(f"Sebagian/semua job gagal disimpan ({len(errors)} error): {errors[:3]}") from e

    return scored


# 6. Jalankan seluruh pipeline langkah 4
def main():
    profile, jobs = load_data()
    model = SentenceTransformer("all-MiniLM-L6-v2")

    profile_emb = get_embeddings([profile_to_text(profile)], model)[0]
    job_embs = get_embeddings([job_to_text(j) for j in jobs], model)

    scored = score_and_save(profile_emb, job_embs, jobs)
    for job in scored[:10]:
        print(f"{job['score']:.4f} | {job.get('title')} - {job.get('company')}")


if __name__ == "__main__":
    main()