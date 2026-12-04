# Search Job Agent

Agent Python untuk mengekstrak profil dari portofolio Markdown dan mencocokkannya dengan lowongan kerja menggunakan AI.

## Struktur Project

```text
search-job/
├── .env                  # API key & base URL (tidak di-commit)
├── portfolio.md          # Profil / CV dalam format Markdown
├── data/
│   └── profile.json      # Hasil ekstraksi profil (JSON tervalidasi)
└── src/
    ├── test_api.py       # Tes koneksi ke API model
    ├── extract_profile.py# Ekstrak portfolio.md -> data/profile.json
    └── utils/
        └── responseAiToText.py
```

## Setup

1. Buat dan aktifkan virtual environment:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. Install dependensi:
   ```bash
   pip install anthropic python-dotenv pydantic
   ```

3. Buat file `.env`:
   ```env
   AI_API_KEY=isi-api-key-anda
   AI_BASE_URL=http://localhost:20128
   ```

## Cara Menjalankan

1. Tes koneksi API:
   ```bash
   python3 src/test_api.py
   ```

2. Ekstrak profil ke JSON:
   ```bash
   python3 src/extract_profile.py
   ```

*(Tips: nanti setiap kali Anda menambah tahap baru—misalnya script pencocokan lowongan—tinggal tambahkan di bagian **Struktur Project** dan **Cara Menjalankan**.)**(Tips: nanti setiap kali Anda menambah tahap baru—misalnya script pencocokan lowongan—tinggal tambahkan di bagian **Struktur Project** dan **Cara Menjalankan**.)*