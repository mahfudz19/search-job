# Search Job Agent

Agent Python untuk mengekstrak profil dari portofolio Markdown dan mencocokkannya dengan lowongan kerja menggunakan AI.

## Struktur Project

```text
search-job/
├── .env                        # API key, base URL, MongoDB URL (tidak di-commit)
├── portfolio.md                # Profil / CV dalam format Markdown
├── pyproject.toml              # Konfigurasi package src/
└── src/
    ├── extract_profile.py      # Ekstrak portfolio.md -> MongoDB (profile)
    ├── db/
    │   └── db.py               # Koneksi MongoDB
    ├── tools/                  # Tool AI: __init__.py (registry), satu file per domain
    │   ├── persona.py
    │   ├── jobs.py
    │   └── calendar.py
    ├── get_job/
    │   ├── dedupe_jobs.py      # Deduplikasi & filter umur lowongan
    │   ├── match_jobs.py       # Hitung kecocokan profil & simpan ke MongoDB (jobs)
    │   └── fetch/
    │       └── jobs_adzuna.py  # Ambil lowongan dari Adzuna API
    └── utils/
        └── responseAiToText.py
```

## Setup

1. Buat dan aktifkan virtual environment:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. Install dependensi dan register package lokal (`src/`):
   ```bash
   pip install -r requirements-ml.txt  # bot saja: requirements.txt
   pip install -e .
   ```

3. Buat file `.env`:
   ```env
   AI_API_KEY=isi-api-key-anda
   AI_BASE_URL=http://localhost:20128
   AI_STT_MODEL=isi-model-speech-to-text-di-9router   # wajib untuk voice note/audio
   # opsional: arahkan STT langsung ke stt-whisper (lokal: http://127.0.0.1:8081), kosong = lewat 9router
   STT_BASE_URL=
   STT_API_KEY=
   MONGODB_URL=isi-mongodb-uri-anda
   ADZUNA_APP_ID=isi-app-id-adzuna
   ADZUNA_APP_KEY=isi-app-key-adzuna
   ```

## Cara Menjalankan

1. Ekstrak profil ke MongoDB:
   ```bash
   python -m extract_profile
   ```

2. Ambil, dedupe, dan cocokkan lowongan ke MongoDB:
   ```bash
   python -m get_job.match_jobs
   ```