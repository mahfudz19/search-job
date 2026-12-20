import os
from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import ConfigurationError, OperationFailure, PyMongoError

load_dotenv()

_client = None


def _ensure_external_id_index(col):
    # sparse pada index compound tetap mengindeks dok tanpa external_id (user_id selalu ada) -> dedupe salah; pakai partial
    keys = [("user_id", 1), ("external_id", 1)]
    opts = dict(unique=True, partialFilterExpression={"external_id": {"$type": "string"}})
    try:
        col.create_index(keys, **opts)
    except OperationFailure:
        col.drop_index("user_id_1_external_id_1")  # index lama (sparse) dari versi sebelumnya
        col.create_index(keys, **opts)

def ensure_indexes(db):
    db["users"].create_index("telegram_id", unique=True, sparse=True)
    db["users"].create_index("status")
    db["chat_history"].create_index("user_id", unique=True)
    db["profile"].create_index("user_id", unique=True, sparse=True)
    db["persona"].create_index([("user_id", 1), ("name", 1)], unique=True)
    db["usage_daily"].create_index([("user_id", 1), ("date", 1)], unique=True)
    db["usage_daily"].create_index([("date", 1), ("total_tokens", -1)])
    db["schedules"].create_index([("user_id", 1), ("time", 1)])
    db["schedules"].create_index([("enabled", 1), ("time", 1)])
    db["finance_settings"].create_index("user_id", unique=True)
    db["transactions"].create_index([("user_id", 1), ("book", 1), ("occurred_at", -1)])
    db["transactions"].create_index([("user_id", 1), ("book", 1), ("type", 1), ("occurred_at", -1)])
    _ensure_external_id_index(db["transactions"])
    db["jobs"].create_index("id", unique=True)
    db["jobs"].create_index("status")
    db["jobs"].create_index([("title_key", 1), ("company_key", 1)])
    db["jobs"].create_index("desc_key")
    db["jobs"].create_index([("detail_status", 1), ("first_seen", 1)])
    db["user_jobs"].create_index([("user_id", 1), ("job_id", 1)], unique=True)
    db["user_jobs"].create_index([("user_id", 1), ("status", 1), ("score", -1)])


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
