import json
from pathlib import Path
from sentence_transformers import SentenceTransformer, util

# 1. Siapkan teks profil dari data/profile.json
profile = json.loads(Path("data/profile.json").read_text(encoding="utf-8"))
all_skills = [s for items in profile["skills"].values() for s in items]
profile_text = (
    f"Level: {profile['level']}. "
    f"Roles: {', '.join(profile['best_fit_roles'])}. "
    f"Skills: {', '.join(all_skills)}. "
)

# 2. Siapkan teks lowongan dari data/jobs.json
jobs = list(json.loads(Path("data/jobs.json").read_text(encoding="utf-8")).values())
job_texts = [f"{j.get('title', '')}. {j.get('description', '')}" for j in jobs]

# 3. Muat model embedding & hitung cosine similarity
model = SentenceTransformer("all-MiniLM-L6-v2")
profile_emb = model.encode(profile_text, convert_to_tensor=True)
job_embs = model.encode(job_texts, convert_to_tensor=True)

scores = util.cos_sim(profile_emb, job_embs)[0].tolist()

# 4. Urutkan dari skor tertinggi, simpan ke data/scored.json & tampilkan 10 teratas
ranked = sorted(zip(scores, jobs), key=lambda x: x[0], reverse=True)

scored_results = [
    {**job, "score": round(score, 4)}
    for score, job in ranked
]

out_path = Path("data/scored.json")
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text(json.dumps(scored_results, indent=2), encoding="utf-8")
print(f"Disimpan {len(scored_results)} lowongan ke {out_path}\n")

for rank, (score, job) in enumerate(ranked[:10], start=1):
    print(f"{rank:2d}. [{score:.4f}] {job.get('title')} — {job.get('company')}")
    print(f"    {job.get('redirect_url')}")