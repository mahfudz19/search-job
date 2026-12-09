from db.db import get_db

TOOLS = [
    {
        "name": "update_persona",
        "description": "Perbarui file persona (SOUL.md, USER.md, atau MEMORY.md) saat user meminta mengubah karakter, info diri, atau mengingat sesuatu.",
        "input_schema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "enum": ["SOUL.md", "USER.md", "MEMORY.md"]},
                "content": {"type": "string", "description": "Teks baru yang akan ditambahkan atau menggantikan isi file"},
                "mode": {"type": "string", "enum": ["append", "replace"], "default": "append"},
            },
            "required": ["filename", "content"],
        },
    },
    {
        "name": "propose_job_action",
        "description": "Tampilkan tombol Setuju/Tolak ke user untuk satu lowongan. Tidak mengubah database.",
        "input_schema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "label": {"type": "string", "description": "Judul singkat lowongan & perusahaan"},
            },
            "required": ["job_id", "label"],
        },
    },
    {
        "name": "get_jobs",
        "description": "Ambil daftar lowongan dari database berdasarkan status dan batas jumlah.",
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["new", "approved", "rejected"]},
                "min_score": {"type": "number"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "get_profile",
        "description": "Ambil profil kandidat saat ini dari database.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

PERSONA_FILES = ("SOUL.md", "USER.md", "MEMORY.md")

def get_persona() -> dict[str, str]:
    docs = get_db()["persona"].find({"_id": {"$in": list(PERSONA_FILES)}})
    return {d["_id"]: d.get("content", "") for d in docs}

def save_persona(name: str, content: str, mode: str = "append") -> bool:
    if name not in PERSONA_FILES:
        return False
    content = content.strip()
    if mode != "replace":
        old = (get_db()["persona"].find_one({"_id": name}) or {}).get("content", "").strip()
        content = f"{old}\n- {content}".strip()
    get_db()["persona"].update_one({"_id": name}, {"$set": {"content": content}}, upsert=True)
    return True

def get_profile():
    return get_db()["profile"].find_one({"_id": "current"})

def get_jobs(status="new", min_score=0.0, limit=10):
    cursor = (get_db()["jobs"]
              .find({"status": status, "score": {"$gte": min_score}})
              .sort("score", -1)
              .limit(limit))
    return list(cursor)

def set_job_status(job_id: str, status: str) -> bool:
    result = get_db()["jobs"].update_one({"id": job_id}, {"$set": {"status": status}})
    return result.matched_count == 1

def get_chat_history(chat_id: int, limit: int = 20) -> list[dict]:
    doc = get_db()["chat_history"].find_one({"_id": chat_id}, {"messages": {"$slice": -limit}})
    return doc.get("messages", []) if doc else []


def append_chat_messages(chat_id: int, new_messages: list[dict], max_history: int = 20):
    get_db()["chat_history"].update_one(
        {"_id": chat_id},
        {"$push": {"messages": {"$each": new_messages, "$slice": -max_history}}},
        upsert=True,
    )