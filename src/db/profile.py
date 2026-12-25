from datetime import datetime, timezone
from typing import Literal, TypedDict

from bson import ObjectId

from db.db import get_db

Level = Literal["entry", "junior", "mid", "senior", "lead"]

class ProfileDoc(TypedDict, total=False):
    user_id: str
    headline: str                      # ringkasan satu baris, misal "Perawat ICU, 6 tahun"
    level: Level
    skills: dict[str, list[str]]       # kategori bebas sesuai profesi, hanya skill teknis
    soft_skills: list[str]
    spoken_languages: list[str]        # bahasa manusia
    experience_years: dict[str, float] # bidang -> tahun
    best_fit_roles: list[str]
    search_keywords: list[str]
    industries: list[str]
    education: list[str]
    certifications: list[str]
    location: str
    preferences: dict                  # diisi user: work_mode, min_salary, dst
    source_hash: str
    model: str
    created_at: datetime
    updated_at: datetime

# field yang boleh diubah lewat update_profile (bukan metadata)
EDITABLE = {
    "headline", "level", "skills", "soft_skills", "spoken_languages", "experience_years", "best_fit_roles", "search_keywords",
    "industries", "education", "certifications", "location", "preferences",
}

def _col():
    return get_db()["profile"]

def _user_ref(user_id: str) -> ObjectId | str:
    return ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id

def get_profile(user_id: str) -> dict | None:
    return _col().find_one({"user_id": _user_ref(user_id)})

def list_profiles() -> list[dict]:
    return list(_col().find({"user_id": {"$exists": True}}))

def is_cached(user_id: str, source_hash: str) -> bool:
    return bool(_col().find_one({"user_id": _user_ref(user_id), "source_hash": source_hash}, {"_id": 1}))

def normalize_location(value: str | None) -> str:
    if value is None:
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2 or not all(parts):
        raise ValueError("Format lokasi harus 'Kota, Negara' (contoh: Makassar, Indonesia).")
    return f"{parts[0]}, {parts[1]}"


def save_profile(user_id: str, data: dict, source_hash: str | None = None, model: str | None = None) -> None:
    """Upsert hasil analisis. `preferences` milik user tidak ikut tertimpa."""
    now = datetime.now(timezone.utc)
    fields = {k: v for k, v in data.items() if k in EDITABLE and k != "preferences"}
    if "location" in fields:
        try:
            fields["location"] = normalize_location(fields["location"])
        except ValueError:
            fields["location"] = ""
    if source_hash:
        fields["source_hash"] = source_hash
    if model:
        fields["model"] = model
    _col().update_one(
        {"user_id": _user_ref(user_id)},
        {"$set": {**fields, "updated_at": now}, "$setOnInsert": {"created_at": now}},
        upsert=True,
    )

def update_profile(user_id: str, fields: dict) -> bool:
    changes = {k: v for k, v in fields.items() if k in EDITABLE}
    if not changes:
        raise ValueError(f"tidak ada field yang bisa diubah, pilih dari: {sorted(EDITABLE)}")
    if "location" in changes:
        changes["location"] = normalize_location(changes["location"])
    changes["updated_at"] = datetime.now(timezone.utc)
    return _col().update_one({"user_id": _user_ref(user_id)}, {"$set": changes}).matched_count == 1

def delete_profile(user_id: str) -> bool:
    return _col().delete_one({"user_id": _user_ref(user_id)}).deleted_count == 1
