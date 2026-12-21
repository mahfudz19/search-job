# API Contract — `get-job` Service

Base URL lokal: `http://localhost:1001`  
Format respons: `application/json; charset=utf-8`

## Autentikasi
Semua endpoint **kecuali** `GET /health` wajib menyertakan header berikut jika `GET_JOB_API_KEY` diatur di `.env`:

```http
X-Api-Key: <GET_JOB_API_KEY>
```

**Error Autentikasi (`401 Unauthorized`):**
```json
{"error": "unauthorized"}
```

---

## 1. Health Check — `GET /health`

Cek status server (dan koneksi MongoDB secara opsional). Tidak butuh `X-Api-Key`.

### Query Parameters
| Parameter | Tipe | Wajib | Keterangan |
| :--- | :--- | :--- | :--- |
| `db` | string | Tidak | Isi `1` untuk ping koneksi MongoDB |

### Response
- **`200 OK`** (tanpa `?db=1`):
  ```json
  {"ok": true}
  ```
- **`200 OK`** (`?db=1` berhasil):
  ```json
  {"ok": true, "db": "ok"}
  ```
- **`503 Service Unavailable`** (`?db=1` gagal):
  ```json
  {"ok": false, "db": "error", "error": "Koneksi MongoDB gagal: ..."}
  ```

---

## 2. Trigger Pencarian Lowongan (Stage 1) — `POST /jobs/search`

Memulai scraping kartu lowongan LinkedIn + dedupe + simpan ke `jobs` & `user_jobs` secara asynchronous di background.

### Headers
- `Content-Type: application/json`
- `X-Api-Key: <GET_JOB_API_KEY>`

### Request Body (JSON)
| Field | Tipe | Wajib | Default | Keterangan |
| :--- | :--- | :--- | :--- | :--- |
| `user_id` | string | **Ya** | - | ID user peminta (disimpan ke `user_jobs` & `job_runs`) |
| `keywords` | string[] \| null | Tidak | `null` | Daftar kata kunci pencarian. Jika `null`, fallback ke `portfolio.json` |
| `location` | string | Tidak | `""` | Lokasi pencarian (jika kosong, fallback ke `Indonesia`) |
| `app_id` | string | Tidak | `"local"` | Identitas aplikasi pemanggil (mis. `"telegram-bot"`) |

**Contoh Request:**
```json
{
  "user_id": "6b20b3f89e8b29456a048726",
  "keywords": ["Frontend Developer", "React.js Developer"],
  "location": "Indonesia",
  "app_id": "telegram-bot"
}
```

### Response
- **`202 Accepted`** (proses dimulai di background):
  ```json
  {
    "run_id": "run_20261221_152022_a28cb2",
    "status": "running"
  }
  ```
- **`400 Bad Request`**:
  ```json
  {"error": "user_id wajib diisi"}
  ```
  atau
  ```json
  {"error": "keywords harus berupa array string"}
  ```
- **`401 Unauthorized`**:
  ```json
  {"error": "unauthorized"}
  ```
- **`409 Conflict`** (Stage 1 atau Stage 2 sedang berjalan):
  ```json
  {"error": "antrean LinkedIn sedang berjalan"}
  ```

---

## 3. Cek Status Run — `GET /jobs/runs/<run_id>`

Mengambil status & hasil proses asynchronous dari collection `job_runs`.

### Path & Query Parameters
| Parameter | Lokasi | Tipe | Wajib | Keterangan |
| :--- | :--- | :--- | :--- | :--- |
| `run_id` | Path | string | **Ya** | ID run dari respons `POST /jobs/search` |

*(Tidak ada query parameter.)*

### Response
- **`200 OK`** (saat `status: "running"`):
  ```json
  {
    "run_id": "run_20261221_152022_a28cb2",
    "app_id": "local",
    "user_id": "6b20b3f89e8b29456a048726",
    "stage": "search",
    "status": "running",
    "params": {"keywords": ["Frontend Developer", "React.js Developer"], "location": "Indonesia"},
    "result": null,
    "error": null,
    "created_at": "2026-12-21 15:20:22.133000",
    "finished_at": null
  }
  ```
- **`200 OK`** (saat `status: "done"`):
  ```json
  {
    "run_id": "run_20261221_152022_a28cb2",
    "app_id": "local",
    "user_id": "6b20b3f89e8b29456a048726",
    "stage": "search",
    "status": "done",
    "params": {"keywords": ["Frontend Developer", "React.js Developer"], "location": "Indonesia"},
    "result": {
      "upserted_global": 7,
      "upserted_user": 7,
      "skipped_dup": 5,
      "skipped_old": 0,
      "pending_details": 7
    },
    "error": null,
    "created_at": "2026-12-21 15:20:22.133000",
    "finished_at": "2026-12-21 15:20:44.543000"
  }
  ```
- **`200 OK`** (saat `status: "failed"`):
  ```json
  {
    "run_id": "run_20261221_151504_e4c4b9",
    "app_id": "default",
    "user_id": "6b20b3f89e8b29456a048726",
    "stage": "search",
    "status": "failed",
    "params": {"keywords": ["Frontend Developer", "React.js Developer"], "location": "Indonesia"},
    "result": null,
    "error": "<pesan error>",
    "created_at": "2026-12-21 15:15:04.567000",
    "finished_at": "2026-12-21 15:15:04.822000"
  }
  ```
- **`400 Bad Request`** (`run_id` kosong, mis. `/jobs/runs/`):
  ```json
  {"error": "run_id wajib diisi"}
  ```
- **`401 Unauthorized`**:
  ```json
  {"error": "unauthorized"}
  ```
- **`404 Not Found`**:
  ```json
  {"error": "run not found"}
  ```

## 4. Trigger Ambil Detail Lowongan (Stage 2) — `POST /jobs/details`

Mengambil detail halaman lowongan LinkedIn (`description`, `criteria`, dan deteksi cara melamar `apply_method`) untuk antrean `jobs` yang berstatus `detail_status: "pending"` secara asynchronous, disimpan per item ke MongoDB.

### Headers
- `Content-Type: application/json`
- `X-Api-Key: <GET_JOB_API_KEY>`

### Request Body (JSON)
| Field | Tipe | Wajib | Default | Keterangan |
| :--- | :--- | :--- | :--- | :--- |
| `user_id` | string | Tidak | `"system"` | ID user/sistem pemicu (dicatat ke `job_runs`) |
| `limit` | integer | Tidak | `10` | Jumlah maksimal lowongan `pending` yang diproses (rentang `1`–`25`) |
| `app_id` | string | Tidak | `"local"` | Identitas aplikasi pemanggil (mis. `"telegram-bot"`) |

**Contoh Request:**
```json
{
  "user_id": "6b20b3f89e8b29456a048726",
  "limit": 10,
  "app_id": "telegram-bot"
}
```

### Response
- **`202 Accepted`** (proses dimulai di background):
  ```json
  {
    "run_id": "run_20261221_154953_71c45b",
    "status": "running"
  }
  ```
- **`400 Bad Request`** (`limit` bukan angka):
  ```json
  {"error": "limit harus angka"}
  ```
- **`401 Unauthorized`**:
  ```json
  {"error": "unauthorized"}
  ```
- **`409 Conflict`** (Stage 1 atau Stage 2 sedang berjalan):
  ```json
  {"error": "antrean LinkedIn sedang berjalan"}
  ```

### Hasil di `GET /jobs/runs/<run_id>` (untuk `stage: "detail"`)
- **`status: "done"`** (batch selesai tanpa kena rate limit):
  ```json
  {
    "run_id": "run_20261221_154953_71c45b",
    "app_id": "local",
    "user_id": "6b20b3f89e8b29456a048726",
    "stage": "detail",
    "status": "done",
    "params": {"limit": 10},
    "result": {
      "done": 7,
      "failed": 0,
      "stopped": false,
      "remaining_pending": 0
    },
    "error": null,
    "created_at": "2026-12-21 15:49:53.578000",
    "finished_at": "2026-12-21 15:51:44.277000"
  }
  ```
- **`status: "partial"`** (berhenti di tengah karena rate limit LinkedIn/`429`, sisa tetap `pending` dan bisa dipanggil ulang):
  ```json
  {
    "run_id": "run_20261221_154809_261e80",
    "app_id": "local",
    "user_id": "6b20b3f89e8b29456a048726",
    "stage": "detail",
    "status": "partial",
    "params": {"limit": 10},
    "result": {
      "done": 0,
      "failed": 0,
      "stopped": true,
      "remaining_pending": 7
    },
    "error": null,
    "created_at": "2026-12-21 15:48:09.444000",
    "finished_at": "2026-12-21 15:49:40.763000"
  }
  ```

---

## 5. Hitung Skor Kecocokan (Stage 3) — `POST /jobs/score`

Menghitung skor kecocokan (`cosine similarity`) antara `profile` user dan lowongan yang sudah berstatus `detail_status: "done"` namun belum memiliki skor di `user_jobs`. Berjalan sinkron dan mencatat riwayat ke `job_runs`.

### Headers
- `Content-Type: application/json`
- `X-Api-Key: <GET_JOB_API_KEY>`

### Request Body (JSON)
| Field | Tipe | Wajib | Default | Keterangan |
| :--- | :--- | :--- | :--- | :--- |
| `profile` | object | **Ya** | - | Profil user (minimal memiliki `best_fit_roles` atau `skills`) |
| `user_id` | string | Tidak* | `profile.user_id` | ID user (*wajib jika tidak ada di `profile.user_id`) |
| `app_id` | string | Tidak | `"local"` | Identitas aplikasi pemanggil |

### Response
- **`200 OK`** (berhasil scoring):
  ```json
  {
    "run_id": "run_20261221_161552_c3b0b5",
    "count": 7,
    "top": [
      {
        "id": "linkedin:4504810185",
        "title": "IT Salesforce (Fluent in English) - Can join ASAP",
        "company": "SIGMATECH",
        "apply_method": "external",
        "score": 0.5655
      }
    ]
  }
  ```
- **`200 OK`** (tidak ada lowongan baru yang perlu di-score):
  ```json
  {"run_id": null, "count": 0, "top": []}
  ```
- **`400 Bad Request`**:
  ```json
  {"error": "profile wajib berupa object JSON"}
  ```
- **`401 Unauthorized`**:
  ```json
  {"error": "unauthorized"}
  ```
- **`409 Conflict`** (detail masih berjalan atau masih ada `pending`):
  ```json
  {"error": "masih ada detail lowongan yang pending", "remaining_pending": 5}
  ```
- **`503 Service Unavailable`** (library ML belum terpasang):
  ```json
  {"error": "library ML (sentence-transformers) belum terpasang"}
  ```

---

## 6. Ambil Daftar Lowongan User — `GET /jobs`

Mengambil daftar lowongan milik user (gabungan `user_jobs` dan `jobs`), diurutkan dari `score` tertinggi lalu `created_at` terbaru.

### Headers
- `X-Api-Key: <GET_JOB_API_KEY>`

### Query Parameters
| Parameter | Tipe | Wajib | Default | Keterangan |
| :--- | :--- | :--- | :--- | :--- |
| `user_id` | string | **Ya** | - | ID user |
| `status` | string | Tidak | `"new"` | Filter status (`new`, `approved`, `rejected`, `applied`, `interview`, `offer`) |
| `min_score` | number | Tidak | - | Batas minimum skor (contoh `0.4`) |
| `limit` | integer | Tidak | `10` | Jumlah maksimal hasil (`1`–`100`) |

### Response
- **`200 OK`**:
  ```json
  {
    "jobs": [
      {
        "id": "linkedin:4504810185",
        "user_id": "6b20b3f89e8b29456a048726",
        "title": "IT Salesforce (Fluent in English) - Can join ASAP",
        "company": "SIGMATECH",
        "location": "Jakarta, Indonesia",
        "status": "new",
        "score": 0.5655,
        "apply_method": "external",
        "apply_url": "https://id.linkedin.com/jobs/view/..."
      }
    ]
  }
  ```
- **`400 Bad Request`**:
  ```json
  {"error": "user_id wajib diisi"}
  ```
- **`401 Unauthorized`**:
  ```json
  {"error": "unauthorized"}
  ```

---

## 7. Ubah Status Lowongan User — `PATCH /jobs/<job_id>/status`

Mengubah status lowongan milik user di collection `user_jobs`.

### Headers
- `Content-Type: application/json`
- `X-Api-Key: <GET_JOB_API_KEY>`

### Path & Request Body (JSON)
| Parameter | Lokasi | Tipe | Wajib | Keterangan |
| :--- | :--- | :--- | :--- | :--- |
| `job_id` | Path | string | **Ya** | ID lowongan, mis. `linkedin:4504810185` |
| `user_id` | Body | string | **Ya** | ID user |
| `status` | Body | string | **Ya** | Salah satu dari: `new`, `approved`, `rejected`, `applied`, `interview`, `offer` |

### Response
- **`200 OK`**:
  ```json
  {"ok": true}
  ```
- **`400 Bad Request`**:
  ```json
  {"error": "status harus salah satu dari ('new', 'approved', 'rejected', 'applied', 'interview', 'offer')"}
  ```
- **`401 Unauthorized`**:
  ```json
  {"error": "unauthorized"}
  ```
- **`404 Not Found`** (kombinasi `user_id` & `job_id` tidak ditemukan):
  ```json
  {"error": "job not found"}
  ```
