# Search Job Agent

Bot Telegram asisten AI pribadi. Fitur utama: pencarian & scoring lowongan kerja, pencatatan keuangan (teks, foto struk, voice) dengan rekap dari email BCA, Gmail & Google Calendar, jadwal otomatis, dan export laporan.

## Prasyarat

- Python 3.13 (sama dengan `Dockerfile`)
- MongoDB (lokal dengan replica set `rs0`, atau MongoDB Atlas)
- Bot Telegram dari [@BotFather](https://t.me/BotFather) dan `chat id` kamu
- Endpoint AI yang kompatibel dengan Anthropic SDK (mis. 9router)
- Opsional: OAuth client Google (Gmail & Calendar), layanan STT (voice), layanan get-job (pencarian lowongan)

## Struktur Project

```text
search-job/
├── .env.example                 # Template konfigurasi (salin ke .env)
├── Dockerfile                   # Image produksi (python:3.13-slim)
├── pyproject.toml               # Paket lokal dari src/
├── requirements.txt             # Dependensi runtime
├── portfolio.md                 # Profil / CV untuk fitur profil
├── .github/workflows/deploy.yml # Deploy otomatis ke Cloud Run
└── src/
    ├── agent.py                 # Loop AI + tool calling
    ├── tick.py                  # Jalankan jadwal otomatis
    ├── bot/                     # Handler Telegram, HTTP server (Tornado), __main__.py
    ├── db/                      # Akses MongoDB per domain (users, transactions, persona, dll.)
    ├── tools/                   # Tool AI: __init__.py (registry), satu file per domain
    ├── get_job/                 # Client layanan scraping & scoring lowongan
    └── utils/                   # Google OAuth, file/STT, export, parser respons AI
```

## Setup Development

1. Buat virtual environment dan install dependensi:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   pip install -e .
   ```
   `pip install -e .` mendaftarkan `src/` sebagai paket, jadi `python -m bot` dan `python -m tick` bisa dijalankan dari root project.

2. Buat `.env` dari template lalu isi nilainya:
   ```bash
   cp .env.example .env
   ```

   Generate `TOKEN_ENC_KEY` (wajib untuk menyimpan token Google):
   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

### Variabel `.env`

| Variabel | Wajib | Keterangan |
|---|---|---|
| `DB_URL` | Ya | URI MongoDB, mis. `mongodb://127.0.0.1:27017/ai-job?replicaSet=rs0` |
| `TELEGRAM_BOT_TOKEN` | Ya | Token dari BotFather |
| `ALLOWED_CHAT_ID` | Ya | Chat ID admin; user lain harus disetujui lewat bot |
| `AI_BASE_URL` | Ya | Base URL endpoint AI |
| `AI_API_KEY` | Ya | API key endpoint AI |
| `AI_MODEL` | Ya | Nama model di endpoint AI |
| `TICK_SECRET` | Untuk jadwal | Secret untuk endpoint `POST /tick` (header `X-Tick-Secret`) |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Untuk Google | OAuth client (Web application) |
| `OAUTH_REDIRECT_URI` | Untuk Google | Mis. `http://localhost:8080/auth/google/callback`; harus didaftarkan di Google Cloud Console |
| `TOKEN_ENC_KEY` | Untuk Google | Fernet key untuk enkripsi refresh token user |
| `GOOGLE_CALENDAR_ID` | Tidak | Default `primary` |
| `GOOGLE_REFRESH_TOKEN` | Tidak | Fallback jika tidak ada user yang login |
| `STT_BASE_URL` / `STT_API_KEY` | Tidak | Layanan speech-to-text untuk voice; kosong = lewat endpoint AI |
| `GET_JOB_API_URL` / `GET_JOB_API_KEY` | Tidak | Layanan scraping & scoring lowongan |
| `WEBHOOK_URL` | Tidak | Base URL publik; jika diisi, bot memakai webhook Telegram |
| `PORT` | Tidak | Port HTTP server (default 8080) |

## Menjalankan (Development)

### Bot

```bash
python -m bot
```

Mode dipilih otomatis:
- **HTTP server + polling**: jika `WEBHOOK_URL`, `OAUTH_REDIRECT_URI`, atau `PORT` terisi. Server Tornado tetap jalan di `PORT` untuk callback OAuth dan `/tick`.
- **Polling saja**: jika ketiganya kosong.

Log tersimpan di `.logs/bot.log` (folder dibuat otomatis).

### Cek koneksi database

```bash
python -m db.db
```

### Jalankan jadwal manual

```bash
python -m tick --force
```

Tanpa `--force`, hanya jadwal yang jatuh tempo (toleransi 45 menit) yang dijalankan.

### Test

```bash
python -m unittest discover -s tests
```

### Jalankan dengan Docker

```bash
docker build -t search-job .
docker run --env-file .env -p 8080:8080 search-job
```

`.env` tidak ikut masuk image (lihat `.dockerignore`), jadi wajib lewat `--env-file`.

## Produksi (Google Cloud Run)

Deploy berjalan otomatis lewat [deploy.yml](/Users/m/Documents/Github/search-job/.github/workflows/deploy.yml) setiap push ke branch `master` (atau manual lewat `workflow_dispatch`).

Alur workflow: build image → push ke Artifact Registry → buat `env.yaml` dari secrets → deploy ke Cloud Run (`asia-southeast2`, 512Mi, `--max-instances 1`) → hapus image lama.

### Setup sekali

1. Buat GitHub environment bernama `ENV_VARS` di repository.
2. Isi secrets berikut:
   - `GCP_SA_KEY` (JSON service account dengan izin deploy Cloud Run & Artifact Registry)
   - `GCP_PROJECT_ID`
   - `TELEGRAM_BOT_TOKEN`, `ALLOWED_CHAT_ID`, `DB_URL`, `AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL`, `GET_JOB_API_URL`, `GET_JOB_API_KEY`, `TICK_SECRET`
3. Push ke `master`.

### Catatan produksi

- **Jumlah instance harus 1.** Bot memakai polling secara default, dan dua instance akan saling berebut update.
- **Pakai webhook agar bot tetap responsif.** Dengan `--min-instances 0`, instance bisa mati saat idle dan polling ikut berhenti. Isi `WEBHOOK_URL` dengan URL service (mis. `https://search-job-xxxxx-as.a.run.app`) agar Telegram yang membangunkan instance.
- **Secrets tambahan untuk Google & STT.** Selain daftar di atas, isi juga `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` (opsional), `GOOGLE_CALENDAR_ID`, `OAUTH_REDIRECT_URI`, `WEBHOOK_URL`, `TOKEN_ENC_KEY`, `STT_BASE_URL`, dan `STT_API_KEY`. Variabel kosong dilewati otomatis.
- **`PORT` tidak perlu diisi.** Cloud Run mengisinya sendiri, dan kehadiran `PORT` otomatis mengaktifkan HTTP server.
- **Redirect OAuth produksi.** Isi secret `OAUTH_REDIRECT_URI` dengan `https://<service>/auth/google/callback` (bukan localhost) dan daftarkan URL yang sama di Google Cloud Console.
- **Jadwal otomatis.** Panggil `POST https://<service>/tick` dengan header `X-Tick-Secret: <TICK_SECRET>` dari scheduler eksternal (mis. Cloud Scheduler) secara berkala.
