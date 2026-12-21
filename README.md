# Job Scraping API (`get-job`)

Microservice Python untuk mencari lowongan LinkedIn, mengambil detail & cara melamar, lalu menghitung skor kecocokan terhadap profil user menggunakan embedding (`sentence-transformers`) dengan MongoDB sebagai penyimpanan.

## Struktur Project

```text
search-job/
├── .env                        # Konfigurasi lokal (tidak di-commit)
├── .env.example                # Contoh environment variable
├── api-contact.md              # Kontrak lengkap REST API
├── Dockerfile                  # Build container service API
├── pyproject.toml              # Konfigurasi package src/ (name = "job-scraping")
├── requirements.txt            # Dependensi Python + ML (PyTorch CPU)
├── portfolio.json              # Contoh profil default (fallback keywords/scoring lokal)
└── src/
    ├── api/
    │   ├── main.py             # HTTP server + autentikasi X-Api-Key
    │   ├── controllers/
    │   │   └── jobs_controller.py
    │   └── services/
    │       ├── search_service.py   # Stage 1: cari & dedupe lowongan
    │       ├── detail_service.py   # Stage 2: ambil detail & deteksi cara melamar
    │       └── score_service.py    # Stage 3: hitung skor kecocokan profil
    ├── db/
    │   ├── db.py               # Koneksi MongoDB & index (jobs, user_jobs, job_runs)
    │   ├── job.py              # Katalog lowongan global
    │   ├── user_jobs.py        # Relasi status & skor per user
    │   └── job_runs.py         # Audit & status proses async
    └── get_job/
        ├── dedupe_jobs.py
        ├── match_jobs.py
        ├── fetch/
        │   └── jobs_linkedin.py
        └── fetch_detail/
            └── job_linkedin.py
```

## Setup

1. Buat dan aktifkan virtual environment:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. Install dependensi dan register package lokal (`src/`):
   ```bash
   pip install -r requirements.txt
   pip install -e .
   ```

3. Salin `.env.example` menjadi `.env` lalu isi nilainya:
   ```env
   PORT=1001
   DB_URL=mongodb://127.0.0.1:27017/job-scraping?replicaSet=rs0
   GET_JOB_API_KEY=isi-api-key-rahasia-anda
   ```

## Cara Menjalankan

**Lokal:**
```bash
PYTHONPATH=src python -m api.main
```

**Docker:**
```bash
docker build -t job-scraping .
docker run --rm -p 1001:1001 -e PORT=1001 --env-file .env job-scraping
```

**Cek kesehatan server & database:**
```bash
curl "http://localhost:1001/health?db=1"
```

Lihat [api-contact.md](./api-contact.md) untuk daftar endpoint, payload, dan contoh respons.