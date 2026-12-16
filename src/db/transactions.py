from datetime import datetime
from typing import Literal, TypedDict
from zoneinfo import ZoneInfo

from bson import ObjectId
from bson.errors import InvalidId
from pymongo.errors import DuplicateKeyError

from db.db import get_db
from db.finance_settings import ensure_default_settings, normalize_key

_WIB = ZoneInfo("Asia/Jakarta")

TxType = Literal["income", "expense"]
TxSource = Literal["text", "photo", "voice", "email"]
VALID_TYPES: tuple[str, ...] = ("income", "expense")
VALID_SOURCES: tuple[str, ...] = ("text", "photo", "voice", "email")


class TransactionDoc(TypedDict, total=False):
    id: str
    user_id: str
    book: str
    type: TxType
    amount: int
    category: str
    note: str
    source: TxSource
    external_id: str
    occurred_at: datetime
    created_at: datetime


def _col():
    return get_db()["transactions"]


def _user_ref(user_id: str) -> ObjectId | str:
    return ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id


def _oid(tx_id: str) -> ObjectId | None:
    try:
        return ObjectId(tx_id)
    except InvalidId:
        return None


def _serialize(doc: dict) -> TransactionDoc:
    d = {**doc, "id": str(doc["_id"])}
    d.pop("_id", None)
    if "user_id" in d and d["user_id"] is not None:
        d["user_id"] = str(d["user_id"])
    return d  # type: ignore[return-value]


def find_unknown_names(settings: dict, items: list[dict]) -> tuple[list[str], list[tuple[str, str]]]:
    """Buku & kategori di items yang belum terdaftar: (buku, [(type, kategori)])."""
    books: list[str] = []
    cats: list[tuple[str, str]] = []
    for it in items:
        book = normalize_key(it.get("book") or settings["default_book"])
        if book and book not in settings["books"] and book not in books:
            books.append(book)
        t, c = it.get("type"), normalize_key(it.get("category") or "")
        if t in VALID_TYPES and c and c not in settings["categories"].get(t, []) and (t, c) not in cats:
            cats.append((t, c))
    return books, cats


def record_transactions(user_id: str, items: list[dict]) -> dict:
    settings = ensure_default_settings(user_id)
    uref = _user_ref(user_id)
    now = datetime.now(_WIB)
    docs: list[dict] = []

    # validasi semua dulu agar item invalid tidak membuat batch tersimpan separuh
    for item in items:
        tx_type = item.get("type")
        if tx_type not in VALID_TYPES:
            raise ValueError(f"Tipe transaksi tidak valid: {tx_type}")

        amount = int(item.get("amount") or 0)
        if amount <= 0:
            raise ValueError("Nominal harus lebih dari 0.")

        book = normalize_key(item.get("book") or settings["default_book"])
        if book not in settings["books"]:
            raise ValueError(f"Buku kas '{book}' tidak terdaftar. Pilihan: {settings['books']}")

        allowed_cats = settings["categories"].get(tx_type, [])
        category = normalize_key(item.get("category") or "")
        if category not in allowed_cats:
            raise ValueError(f"Kategori '{category}' tidak valid untuk {tx_type}. Pilihan: {allowed_cats}")

        source = item.get("source") or "text"
        if source not in VALID_SOURCES:
            raise ValueError(f"Sumber tidak valid: {source}")

        doc: dict = {
            "user_id": uref,
            "book": book,
            "type": tx_type,
            "amount": amount,
            "category": category,
            "note": (item.get("note") or "").strip(),
            "source": source,
            "occurred_at": item.get("occurred_at") or now,
            "created_at": now,
        }
        ext_id = (item.get("external_id") or "").strip()
        if ext_id:
            doc["external_id"] = ext_id
        docs.append(doc)

    inserted: list[TransactionDoc] = []
    skipped: list[str] = []
    for doc in docs:
        try:
            doc["_id"] = _col().insert_one(doc).inserted_id
            inserted.append(_serialize(doc))
        except DuplicateKeyError:
            if "external_id" not in doc:
                raise
            skipped.append(doc["external_id"])

    return {"inserted": inserted, "skipped": skipped}


def list_transactions(
    user_id: str,
    book: str | None = None,
    tx_type: str | None = None,
    category: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = 20,
) -> list[TransactionDoc]:
    query: dict = {"user_id": _user_ref(user_id)}
    if book:
        query["book"] = normalize_key(book)
    if tx_type in VALID_TYPES:
        query["type"] = tx_type
    if category:
        query["category"] = normalize_key(category)
    if start or end:
        rng: dict = {}
        if start:
            rng["$gte"] = start
        if end:
            rng["$lt"] = end
        query["occurred_at"] = rng

    cursor = _col().find(query).sort("occurred_at", -1).limit(max(1, min(limit, 100)))
    return [_serialize(d) for d in cursor]


def update_transaction(tx_id: str, user_id: str, **fields) -> bool:
    oid = _oid(tx_id)
    if oid is None:
        return False
    uref = _user_ref(user_id)
    existing = _col().find_one({"_id": oid, "user_id": uref})
    if existing is None:
        return False

    settings = ensure_default_settings(user_id)
    updates: dict = {}
    tx_type = fields.get("type", existing["type"])
    if "type" in fields and fields["type"] is not None:
        if tx_type not in VALID_TYPES:
            raise ValueError(f"Tipe transaksi tidak valid: {tx_type}")
        updates["type"] = tx_type

    if "amount" in fields and fields["amount"] is not None:
        amt = int(fields["amount"])
        if amt <= 0:
            raise ValueError("Nominal harus lebih dari 0.")
        updates["amount"] = amt

    if "book" in fields and fields["book"] is not None:
        book = normalize_key(fields["book"])
        if book not in settings["books"]:
            raise ValueError(f"Buku kas '{book}' tidak terdaftar.")
        updates["book"] = book

    if "category" in fields and fields["category"] is not None:
        cat = normalize_key(fields["category"])
        allowed = settings["categories"].get(tx_type, [])
        if cat not in allowed:
            raise ValueError(f"Kategori '{cat}' tidak valid untuk {tx_type}.")
        updates["category"] = cat

    if "note" in fields and fields["note"] is not None:
        updates["note"] = str(fields["note"]).strip()

    if "occurred_at" in fields and fields["occurred_at"] is not None:
        updates["occurred_at"] = fields["occurred_at"]

    if not updates:
        return False
    return _col().update_one({"_id": oid, "user_id": uref}, {"$set": updates}).matched_count == 1


def delete_transaction(tx_id: str, user_id: str) -> bool:
    oid = _oid(tx_id)
    if oid is None:
        return False
    return _col().delete_one({"_id": oid, "user_id": _user_ref(user_id)}).deleted_count == 1


def summarize_transactions(
    user_id: str,
    book: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> dict:
    match: dict = {"user_id": _user_ref(user_id)}
    if book:
        match["book"] = normalize_key(book)
    if start or end:
        rng: dict = {}
        if start:
            rng["$gte"] = start
        if end:
            rng["$lt"] = end
        match["occurred_at"] = rng

    pipeline = [
        {"$match": match},
        {
            "$group": {
                "_id": {"type": "$type", "category": "$category"},
                "total": {"$sum": "$amount"},
                "count": {"$sum": 1},
            }
        },
        {"$sort": {"total": -1}},
    ]
    rows = list(_col().aggregate(pipeline))
    by_category: dict[str, dict[str, int]] = {"income": {}, "expense": {}}
    total_income = 0
    total_expense = 0
    for r in rows:
        t = r["_id"]["type"]
        c = r["_id"]["category"]
        amt = int(r["total"])
        if t == "income":
            total_income += amt
        elif t == "expense":
            total_expense += amt
        by_category.setdefault(t, {})[c] = amt

    return {
        "total_income": total_income,
        "total_expense": total_expense,
        "balance": total_income - total_expense,
        "by_category": by_category,
    }
