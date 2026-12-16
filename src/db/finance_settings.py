import re
from datetime import datetime
from typing import Literal, TypedDict
from zoneinfo import ZoneInfo

from bson import ObjectId
from pymongo import ReturnDocument

from db.db import get_db

_WIB = ZoneInfo("Asia/Jakarta")

TxType = Literal["income", "expense"]

DEFAULT_BOOKS: tuple[str, ...] = ("pribadi",)
DEFAULT_CATEGORIES: dict[TxType, tuple[str, ...]] = {
    "income": ("gaji", "omset", "hadiah"),
    "expense": (
        "makan_minum",
        "belanja",
        "hiburan",
        "pulsa",
        "transportasi",
        "kucing",
        "kesehatan",
        "lainnya",
    ),
}
LOCKED_EXPENSE_CATEGORY = "lainnya"
MAX_NAME = 20  # callback_data Telegram maks 64 byte; nama masuk ke tombol


class FinanceSettingsDoc(TypedDict, total=False):
    id: str
    user_id: str
    books: list[str]
    default_book: str
    ask_book_on_ambiguous: bool
    categories: dict[str, list[str]]
    created_at: datetime
    updated_at: datetime


def _col():
    return get_db()["finance_settings"]


def _tx_col():
    return get_db()["transactions"]


def _user_ref(user_id: str) -> ObjectId | str:
    return ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id


def normalize_key(raw: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")
    return key


def _name_error(key: str, label: str) -> str | None:
    if not key:
        return f"Nama {label} tidak valid."
    if len(key) > MAX_NAME:
        return f"Nama {label} maksimal {MAX_NAME} karakter."
    return None


def _serialize(doc: dict | None) -> FinanceSettingsDoc | None:
    if doc is None:
        return None
    d = {**doc, "id": str(doc["_id"])}
    d.pop("_id", None)
    if "user_id" in d and d["user_id"] is not None:
        d["user_id"] = str(d["user_id"])
    return d  # type: ignore[return-value]


def get_settings(user_id: str) -> FinanceSettingsDoc | None:
    return _serialize(_col().find_one({"user_id": _user_ref(user_id)}))


def ensure_default_settings(user_id: str) -> FinanceSettingsDoc:
    now = datetime.now(_WIB)
    doc = _col().find_one_and_update(
        {"user_id": _user_ref(user_id)},
        {
            "$setOnInsert": {
                "user_id": _user_ref(user_id),
                "books": list(DEFAULT_BOOKS),
                "default_book": DEFAULT_BOOKS[0],
                "ask_book_on_ambiguous": False,
                "categories": {k: list(v) for k, v in DEFAULT_CATEGORIES.items()},
                "created_at": now,
                "updated_at": now,
            }
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return _serialize(doc)  # type: ignore[return-value]


def add_book(user_id: str, name: str) -> tuple[bool, str]:
    key = normalize_key(name)
    if err := _name_error(key, "buku kas"):
        return False, err
    settings = ensure_default_settings(user_id)
    if key in settings["books"]:
        return False, f"Buku kas '{key}' sudah ada."
    _col().update_one(
        {"user_id": _user_ref(user_id)},
        {"$push": {"books": key}, "$set": {"updated_at": datetime.now(_WIB)}},
    )
    return True, key


def set_default_book(user_id: str, book: str) -> tuple[bool, str]:
    key = normalize_key(book)
    settings = get_settings(user_id)
    if not settings or key not in settings["books"]:
        return False, f"Buku kas '{key}' tidak ditemukan."
    _col().update_one(
        {"user_id": _user_ref(user_id)},
        {"$set": {"default_book": key, "updated_at": datetime.now(_WIB)}},
    )
    return True, key


def set_ask_book(user_id: str, enabled: bool) -> bool:
    ensure_default_settings(user_id)
    return _col().update_one(
        {"user_id": _user_ref(user_id)},
        {"$set": {"ask_book_on_ambiguous": bool(enabled), "updated_at": datetime.now(_WIB)}},
    ).matched_count == 1


def add_category(user_id: str, tx_type: TxType, name: str) -> tuple[bool, str]:
    if tx_type not in ("income", "expense"):
        return False, "Tipe transaksi harus 'income' atau 'expense'."
    key = normalize_key(name)
    if err := _name_error(key, "kategori"):
        return False, err
    settings = ensure_default_settings(user_id)
    existing = settings["categories"].get(tx_type, [])
    if key in existing:
        return False, f"Kategori '{key}' sudah ada."
    _col().update_one(
        {"user_id": _user_ref(user_id)},
        {"$push": {f"categories.{tx_type}": key}, "$set": {"updated_at": datetime.now(_WIB)}},
    )
    return True, key


def rename_book(user_id: str, old_name: str, new_name: str) -> tuple[bool, str]:
    old_key = normalize_key(old_name)
    new_key = normalize_key(new_name)
    if err := _name_error(new_key, "buku kas baru"):
        return False, err
    settings = get_settings(user_id)
    if not settings or old_key not in settings["books"]:
        return False, f"Buku kas '{old_key}' tidak ditemukan."
    if new_key in settings["books"]:
        return False, f"Buku kas '{new_key}' sudah ada."

    new_books = [new_key if b == old_key else b for b in settings["books"]]
    new_default = new_key if settings["default_book"] == old_key else settings["default_book"]
    uref = _user_ref(user_id)
    _col().update_one(
        {"user_id": uref},
        {"$set": {"books": new_books, "default_book": new_default, "updated_at": datetime.now(_WIB)}},
    )
    _tx_col().update_many({"user_id": uref, "book": old_key}, {"$set": {"book": new_key}})
    return True, new_key


def rename_category(user_id: str, tx_type: TxType, old_name: str, new_name: str) -> tuple[bool, str]:
    if tx_type not in ("income", "expense"):
        return False, "Tipe transaksi harus 'income' atau 'expense'."
    old_key = normalize_key(old_name)
    new_key = normalize_key(new_name)
    if tx_type == "expense" and old_key == LOCKED_EXPENSE_CATEGORY:
        return False, "Kategori 'lainnya' tidak boleh diubah."
    if err := _name_error(new_key, "kategori baru"):
        return False, err
    settings = get_settings(user_id)
    cats = (settings or {}).get("categories", {}).get(tx_type, [])
    if old_key not in cats:
        return False, f"Kategori '{old_key}' tidak ditemukan."
    if new_key in cats:
        return False, f"Kategori '{new_key}' sudah ada."

    new_cats = [new_key if c == old_key else c for c in cats]
    uref = _user_ref(user_id)
    _col().update_one(
        {"user_id": uref},
        {"$set": {f"categories.{tx_type}": new_cats, "updated_at": datetime.now(_WIB)}},
    )
    _tx_col().update_many(
        {"user_id": uref, "type": tx_type, "category": old_key},
        {"$set": {"category": new_key}},
    )
    return True, new_key


def delete_book(
    user_id: str,
    book: str,
    mode: Literal["check", "move", "purge"] = "check",
    target_book: str | None = None,
) -> dict:
    key = normalize_key(book)
    settings = get_settings(user_id)
    if not settings or key not in settings["books"]:
        return {"ok": False, "error": f"Buku kas '{key}' tidak ditemukan."}
    if len(settings["books"]) <= 1:
        return {"ok": False, "error": "Buku kas terakhir tidak bisa dihapus."}

    uref = _user_ref(user_id)
    count = _tx_col().count_documents({"user_id": uref, "book": key})
    if count > 0 and mode == "check":
        return {"ok": False, "needs_confirm": True, "count": count}

    remaining = [b for b in settings["books"] if b != key]
    if count > 0 and mode == "move":
        target = normalize_key(target_book) if target_book else remaining[0]
        if target not in remaining:
            return {"ok": False, "error": f"Buku tujuan '{target}' tidak valid."}
        _tx_col().update_many({"user_id": uref, "book": key}, {"$set": {"book": target}})
    elif count > 0 and mode == "purge":
        _tx_col().delete_many({"user_id": uref, "book": key})

    new_default = settings["default_book"]
    if new_default == key:
        new_default = normalize_key(target_book) if (mode == "move" and target_book) else remaining[0]

    _col().update_one(
        {"user_id": uref},
        {"$set": {"books": remaining, "default_book": new_default, "updated_at": datetime.now(_WIB)}},
    )
    return {"ok": True, "deleted": key, "affected": count}


def delete_category(
    user_id: str,
    tx_type: TxType,
    category: str,
    mode: Literal["check", "move"] = "check",
    target_category: str | None = None,
) -> dict:
    if tx_type not in ("income", "expense"):
        return {"ok": False, "error": "Tipe transaksi harus 'income' atau 'expense'."}
    key = normalize_key(category)
    if tx_type == "expense" and key == LOCKED_EXPENSE_CATEGORY:
        return {"ok": False, "error": "Kategori 'lainnya' tidak boleh dihapus."}

    settings = get_settings(user_id)
    cats = (settings or {}).get("categories", {}).get(tx_type, [])
    if key not in cats:
        return {"ok": False, "error": f"Kategori '{key}' tidak ditemukan."}
    if len(cats) <= 1:
        return {"ok": False, "error": "Kategori terakhir tidak bisa dihapus."}

    uref = _user_ref(user_id)
    count = _tx_col().count_documents({"user_id": uref, "type": tx_type, "category": key})
    if count > 0 and mode == "check":
        return {"ok": False, "needs_confirm": True, "count": count}

    remaining = [c for c in cats if c != key]
    if count > 0 and mode == "move":
        fallback = (
            normalize_key(target_category)
            if target_category
            else (LOCKED_EXPENSE_CATEGORY if tx_type == "expense" else remaining[0])
        )
        if fallback not in remaining:
            return {"ok": False, "error": f"Kategori tujuan '{fallback}' tidak valid."}
        _tx_col().update_many(
            {"user_id": uref, "type": tx_type, "category": key},
            {"$set": {"category": fallback}},
        )

    _col().update_one(
        {"user_id": uref},
        {"$set": {f"categories.{tx_type}": remaining, "updated_at": datetime.now(_WIB)}},
    )
    return {"ok": True, "deleted": key, "affected": count}
