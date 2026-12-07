import json
from pathlib import Path

import numpy as np
from sentence_transformers import SentenceTransformer

PROFILE_PATH = Path("data/profile.json")
JOBS_PATH = Path("data/jobs.json")
OUT_PATH = Path("data/scored.json")
MODEL_NAME = "all-MiniLM-L6-v2"


# 1. Baca input dari langkah sebelumnya
def load_data():
    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    jobs_data = json.loads(JOBS_PATH.read_text(encoding="utf-8"))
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
        score = cosine_similarity(profile_emb, job_emb)
        scored.append({**job, "score": round(score, 4)})

    scored.sort(key=lambda x: x["score"], reverse=True)
    OUT_PATH.write_text(json.dumps(scored, indent=2, ensure_ascii=False), encoding="utf-8")
    return scored


# 6. Jalankan seluruh pipeline langkah 4
def main():
    profile, jobs = load_data()
    model = SentenceTransformer(MODEL_NAME)

    profile_emb = get_embeddings([profile_to_text(profile)], model)[0]
    job_embs = get_embeddings([job_to_text(j) for j in jobs], model)

    scored = score_and_save(profile_emb, job_embs, jobs)
    for job in scored[:10]:
        print(f"{job['score']:.4f} | {job.get('title')} - {job.get('company')}")


if __name__ == "__main__":
    main()