import os
from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import ConfigurationError, OperationFailure, PyMongoError

load_dotenv()

_client = None


def ensure_indexes(db):
    db["jobs"].create_index("id", unique=True)
    db["jobs"].create_index([("detail_status", 1), ("first_seen", 1)])
    db["jobs"].create_index([("title_key", 1), ("company_key", 1)])

    db["user_jobs"].create_index([("user_id", 1), ("job_id", 1)], unique=True)
    db["user_jobs"].create_index([("user_id", 1), ("status", 1), ("score", -1)])

    db["job_runs"].create_index("run_id", unique=True)
    db["job_runs"].create_index([("user_id", 1), ("created_at", -1)])
    db["job_runs"].create_index([("stage", 1), ("status", 1)])


def get_db():
    global _client
    if _client is None:
        url = os.environ.get("DB_URL")
        if not url:
            raise ValueError("DB_URL belum diatur di .env")
        try:
            _client = MongoClient(url, serverSelectionTimeoutMS=5000)
            ensure_indexes(_client.get_default_database())
        except ConfigurationError as e:
            raise ConnectionError(f"DNS/konfigurasi MongoDB gagal (coba cek DNS 8.8.8.8 atau pakai URI mongodb:// non-SRV): {e}") from e
        except PyMongoError as e:
            raise ConnectionError(f"Koneksi MongoDB gagal: {e}") from e
    return _client.get_default_database()


def test_connection() -> bool:
    get_db().command("ping")
    return True


if __name__ == "__main__":
    try:
        test_connection()
        print("Koneksi MongoDB berhasil:", get_db().name)
    except ConnectionError as e:
        print("Error:", e)
        raise SystemExit(1)
