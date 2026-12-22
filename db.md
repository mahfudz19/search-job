# Dokumentasi Struktur Database (`get-job`)

Database MongoDB terdiri dari 3 koleksi utama untuk memisahkan data lowongan global, status/skor per user, dan riwayat eksekusi pipeline:

1. `jobs` (`src/db/job.py`) — katalog lowongan global (deduplikasi lintas user).
2. `user_jobs` (`src/db/user_jobs.py`) — relasi many-to-many antara `user_id` dan `jobs.id`, menyimpan status lamaran serta skor kecocokan per user.
3. `job_runs` (`src/db/job_runs.py`) — audit log & lock status eksekusi pipeline (`search`, `detail`, `score`).

Relasi:
`job_runs.user_id` ──> `user_jobs.user_id`
`user_jobs.job_id` ──> `jobs.id`

---

## 1. Koleksi `jobs`

Menyimpan data lowongan global agar scraping detail (Stage 2) cukup dilakukan sekali dan dapat dipakai bersama oleh semua user.

### Indeks (`src/db/db.py`)
- `id` (unique)
- `(detail_status, first_seen)` — query antrean Stage 2 (`pending_detail_ids`)
- `(title_key, company_key)` — lookup deduplikasi judul & perusahaan

### Field

| Field | Tipe | Asal / Tahap | Tujuan & Nilai |
| --- | --- | --- | --- |
| `id` | `string` | Stage 1 (`$setOnInsert`) | Primary key unik lowongan (contoh: `"linkedin:123456"`). |
| `source` | `string` | Stage 1 (`$setOnInsert`) | Sumber portal lowongan (mis. `"linkedin"`). |
| `title` | `string` | Stage 1 (`$setOnInsert`) | Judul posisi lowongan. |
| `company` | `string` | Stage 1 (`$setOnInsert`) | Nama perusahaan. |
| `location` | `string` | Stage 1 (`$setOnInsert`) | Lokasi kerja yang tercantum. |
| `title_key` | `string` | Stage 1 (`$setOnInsert`) | Normalisasi judul untuk deduplikasi lintas posting. |
| `company_key` | `string` | Stage 1 (`$setOnInsert`) | Normalisasi nama perusahaan untuk deduplikasi lintas posting. |
| `created` | `datetime \| null` | Stage 1 (`$setOnInsert`) | Waktu lowongan dipublikasikan di sumber (UTC), hasil konversi `_to_dt`. |
| `first_seen` | `datetime` | Stage 1 (`$setOnInsert`) | Waktu pertama kali lowongan ditemukan sistem (UTC); dipakai untuk urutan antrean `pending_detail_ids`. |
| `apply_url` | `string` | Stage 1 (`$setOnInsert`) | URL halaman lowongan di portal sumber. |
| `also_posted` | `list[dict/str]` | Stage 1 (`$addToSet`) | Daftar lokasi/posting duplikat lain dari lowongan yang sama (`title_key` + `company_key` sama). |
| `detail_status` | `string` | Stage 1 default `"pending"`, diupdate Stage 2 | Status pengambilan detail: `"pending"` (belum diambil), `"done"` (berhasil), `"failed"` (gagal/deskripsi kosong), `"error"` (exception saat parsing). |
| `description` | `string` | Stage 2 (`update_job_detail`) | Teks lengkap deskripsi lowongan; dipakai untuk scoring Stage 3. |
| `criteria` | `dict` | Stage 2 (`update_job_detail`) | Metadata kriteria dari halaman detail (mis. seniority, employment type, job function, industries). |
| `apply_type` | `string` | Stage 1 default `"unknown"`, diupdate Stage 2 | Jenis mekanisme lamar: `"easy_apply"`, `"external"`, atau `"unknown"`. |
| `apply_method` | `string` | Stage 1 default `"unknown"`, diupdate Stage 2 | Metode lamar spesifik: `"email"`, `"external_url"`, `"easy_apply"`, `"external"`, atau `"unknown"`. |
| `external_apply_url` | `string \| null` | Stage 2 (`update_job_detail`) | URL eksternal perusahaan untuk melamar jika tersedia. |
| `apply_emails` | `list[string]` | Stage 2 (`update_job_detail`) | Daftar alamat email rekrutmen yang diekstrak dari deskripsi/halaman detail. |
| `apply_urls` | `list[string]` | Stage 2 (`update_job_detail`) | Daftar URL lamar tambahan yang ditemukan di deskripsi. |
| `requires_login_for_url` | `bool` | Stage 2 (`update_job_detail`) | `true` jika `apply_type == "external"` tetapi `external_apply_url` tidak bisa diambil tanpa login. |
| `can_email` | `bool` | Stage 2 (`update_job_detail`) | Penanda apakah lowongan bisa dilamar langsung via email (`apply_emails` tersedia). |

> Catatan: `bulk_upsert_jobs` memakai `$setOnInsert` untuk field Stage 1 sehingga data & hasil Stage 2 yang sudah tersimpan tidak tertimpa saat lowongan yang sama ditemukan lagi. Field `status` dan `score` di `list_jobs()` / `count_jobs()` adalah helper legacy sebelum pemisahan ke `user_jobs`.

---

## 2. Koleksi `user_jobs`

Menghubungkan user dengan lowongan di `jobs` serta menyimpan state personal (kecocokan keyword, skor AI, dan progres lamaran).

### Indeks (`src/db/db.py`)
- `(user_id, job_id)` (unique)
- `(user_id, status, score)` (descending pada `score`) — sorting daftar lowongan per user (`list_user_jobs`)

### Field

| Field | Tipe | Asal / Tahap | Tujuan & Nilai |
| --- | --- | --- | --- |
| `user_id` | `string` | Stage 1 (`$setOnInsert`) | Identitas user pemilik relasi (hasil `.strip()`). |
| `job_id` | `string` | Stage 1 (`$setOnInsert`) | Referensi ke `jobs.id`. |
| `status` | `string` | Stage 1 default `"new"`, diupdate user | Progres lamaran user. Nilai valid (`_STATUSES`): `"new"`, `"approved"`, `"rejected"`, `"applied"`, `"interview"`, `"offer"`. Tidak ditimpa saat re-upsert. |
| `score` | `float \| null` | Stage 1 `null`, diupdate Stage 3 | Skor kecocokan profil user terhadap `jobs.description` (`update_user_job_score`). `null` menandakan belum di-score (`pending_score_job_ids`). Tidak ditimpa saat re-upsert. |
| `matched_keywords` | `list[string]` | Stage 1 (`$addToSet`) | Akumulasi keyword pencarian user yang cocok dengan lowongan ini. |
| `created_at` | `datetime` | Stage 1 (`$setOnInsert`) | Waktu relasi user–job pertama kali dibuat (UTC). |
| `updated_at` | `datetime` | Stage 1/3/User (`$set`) | Waktu pembaruan terakhir (`bulk_upsert_user_jobs`, `update_user_job_status`, `update_user_job_score`). |

> Catatan: `list_user_jobs()` menggabungkan dokumen `jobs` dan `user_jobs` (`{**job_doc, **user_job_doc, "user_id": str(...), "id": job_id}`), sehingga field user (`status`, `score`, `matched_keywords`, dll.) menimpa field bernama sama jika ada.

---

## 3. Koleksi `job_runs`

Mencatat setiap eksekusi pipeline asynchronous/synchronous agar status proses bisa dipantau dan dicegah dari eksekusi ganda.

### Indeks (`src/db/db.py`)
- `run_id` (unique)
- `(user_id, created_at)` (descending pada `created_at`) — riwayat run per user
- `(stage, status)` — pengecekan proses aktif (`has_running_stage`)

### Field

| Field | Tipe | Asal / Tahap | Tujuan & Nilai |
| --- | --- | --- | --- |
| `run_id` | `string` | `start_run` | ID unik eksekusi berformat `run_YYYYMMDD_HHMMSS_<6_hex>`. |
| `app_id` | `string` | `start_run` | Identitas aplikasi/klien pemanggil (default `"local"`). |
| `user_id` | `string` | `start_run` | ID user pemicu run, atau `"system"` untuk batch detail. |
| `stage` | `string` | `start_run` | Tahap pipeline yang dijalankan: `"search"` (Stage 1), `"detail"` (Stage 2), atau `"score"` (Stage 3). |
| `status` | `string` | `start_run` -> `finish_run` | Status eksekusi: `"running"` (saat mulai), lalu `"done"`, `"partial"` (berhenti di tengah batch detail), atau `"failed"`. |
| `params` | `dict` | `start_run` | Parameter input saat run dimulai (mis. `{"keywords": [...], "location": "..."}`, `{"limit": 10}`, atau `{"job_count": N}`). |
| `result` | `dict \| null` | `finish_run` | Ringkasan metrik hasil saat selesai (mis. `upserted_global`, `done`, `failed`, `remaining_pending`, `count`). `null` saat masih running/gagal. |
| `error` | `string \| null` | `finish_run` | Pesan error jika `status == "failed"`; `null` jika tidak ada error. |
| `created_at` | `datetime` | `start_run` | Waktu eksekusi dimulai (UTC). |
| `finished_at` | `datetime \| null` | `finish_run` | Waktu eksekusi selesai (UTC); `null` selama masih `"running"`. |

---

## 4. Ringkasan Alur Data Pipeline

1. **Stage 1 (`stage = "search"`, `search_service.py`)**
   - `start_run` membuat log `job_runs` (`status: "running"`).
   - `bulk_upsert_jobs` menyimpan lowongan baru ke `jobs` dengan `detail_status: "pending"`.
   - `bulk_upsert_user_jobs` menautkan lowongan ke `user_jobs` dengan `status: "new"`, `score: null`, dan `matched_keywords`.
   - `finish_run` menutup log dengan metrik hasil.

2. **Stage 2 (`stage = "detail"`, `detail_service.py`)**
   - `pending_detail_ids` mengambil `jobs.id` dengan `detail_status == "pending"` urut `first_seen` terlama.
   - `update_job_detail` mengisi `description`, `criteria`, info `apply_*`, dan mengubah `detail_status` menjadi `"done"` / `"failed"` / `"error"`.

3. **Stage 3 (`stage = "score"`, `score_service.py`)**
   - Memastikan tidak ada `jobs` yang `detail_status == "pending"`.
   - `pending_score_job_ids(user_id)` mencari `user_jobs` dengan `score: null` yang `jobs.detail_status == "done"`.
   - `update_user_job_score` menyimpan `score` ke `user_jobs`.
