import secrets
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from db.finance_settings import (
    add_book,
    add_category,
    ensure_default_settings,
    get_settings,
    LOCKED_EXPENSE_CATEGORY,
    MAX_NAME,
    normalize_key,
    rename_book,
    rename_category,
)
from db.transactions import (
    delete_transaction,
    find_unknown_names,
    list_transactions,
    record_transactions,
    summarize_transactions,
    update_transaction,
)
from tools import get_tool_context, tool

_WIB = ZoneInfo("Asia/Jakarta")
_PENDING_TTL = 30 * 60
# ponytail: konfirmasi tertunda disimpan di memori proses; hilang saat restart. Pindah ke DB jika butuh multi-proses.
_PENDING: dict[str, dict] = {}


def stash_pending(user_id: str, payload: dict) -> str:
    now = time.time()
    for k in [k for k, v in _PENDING.items() if now - v["ts"] > _PENDING_TTL]:
        del _PENDING[k]
    token = secrets.token_urlsafe(6)
    _PENDING[token] = {"user_id": user_id, "ts": now, "payload": payload}
    return token


def take_pending(token: str, user_id: str) -> dict | None:
    entry = _PENDING.get(token)
    if entry is None or entry["user_id"] != user_id or time.time() - entry["ts"] > _PENDING_TTL:
        _PENDING.pop(token, None)
        return None
    return _PENDING.pop(token)["payload"]


def rp(amount: int) -> str:
    return f"Rp{amount:,}".replace(",", ".")


def label(key: str) -> str:
    return key.replace("_", " ").title()


def format_tx(tx: dict) -> str:
    kind = "Pemasukan" if tx["type"] == "income" else "Pengeluaran"
    note = f" — {tx['note']}" if tx.get("note") else ""
    return f"✅ [{label(tx['book'])}] {kind} {rp(tx['amount'])} · {label(tx['category'])}{note}"


def commit_pending(user_id: str, payload: dict, create: bool) -> dict:
    """Jalankan konfirmasi tombol: kind=tx (catat, create buku/kategori baru atau fallback) / rename."""
    if payload["kind"] == "rename":
        if payload["target"] == "book":
            ok, res = rename_book(user_id, payload["old"], payload["new"])
        else:
            ok, res = rename_category(user_id, payload["type"], payload["old"], payload["new"])
        return {"ok": ok, "name": res} if ok else {"ok": False, "error": res}

    items = payload["items"]
    if create:
        for b in payload["books"]:
            add_book(user_id, b)
        for t, c in payload["cats"]:
            add_category(user_id, t, c)
    else:
        default = (get_settings(user_id) or ensure_default_settings(user_id))["default_book"]
        unknown_books, unknown_cats = set(payload["books"]), set(payload["cats"])
        items = [
            {
                **it,
                "book": default if normalize_key(it.get("book") or default) in unknown_books else it.get("book"),
                "category": LOCKED_EXPENSE_CATEGORY
                if (it.get("type"), normalize_key(it.get("category") or "")) in unknown_cats
                else it.get("category"),
            }
            for it in items
        ]
    try:
        res = record_transactions(user_id, items)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, **res}


def _parse_dt(val: str | None) -> datetime | None:
    if not val:
        return None
    s = val.strip()
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=_WIB) if dt.tzinfo is None else dt


def _period_range(period: str | None, start_date: str | None, end_date: str | None) -> tuple[datetime | None, datetime | None]:
    if start_date or end_date:
        s = _parse_dt(start_date)
        e = _parse_dt(end_date)
        if e and len((end_date or "").strip()) == 10:
            e = e + timedelta(days=1)
        return s, e

    now = datetime.now(_WIB)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "today":
        return today_start, today_start + timedelta(days=1)
    if period == "week":
        week_start = today_start - timedelta(days=now.weekday())
        return week_start, week_start + timedelta(days=7)
    if period == "month":
        month_start = today_start.replace(day=1)
        next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
        return month_start, next_month
    return None, None


@tool(
    "finance",
    "Kelola pencatatan keuangan (pemasukan/pengeluaran), rekap, dan pengaturan buku kas/kategori. "
    "Permintaan export/unduh/excel/spreadsheet pakai tool export, jangan tampilkan tabel/CSV di chat.",
    {
        "action": {
            "type": "string",
            "enum": [
                "record",
                "list",
                "summary",
                "update",
                "delete",
                "settings",
                "add_book",
                "add_category",
                "rename_book",
                "rename_category",
            ],
        },
        "items": {
            "type": "array",
            "description": "Daftar transaksi untuk action=record",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ["income", "expense"]},
                    "amount": {"type": "integer", "description": "Nominal Rupiah bulat > 0"},
                    "category": {"type": "string", "description": "Harus sesuai kategori aktif user"},
                    "book": {"type": "string", "description": "Buku kas (opsional, default buku utama)"},
                    "note": {"type": "string", "description": "Catatan singkat transaksi"},
                    "source": {"type": "string", "enum": ["text", "photo", "voice", "email"]},
                    "external_id": {"type": "string", "description": "ID unik sumber misal gmail:<msg_id> untuk anti-dobel"},
                    "occurred_at": {"type": "string", "description": "Waktu ISO8601 WIB jika bukan sekarang"},
                },
                "required": ["type", "amount", "category"],
            },
        },
        "tx_id": {"type": "string", "description": "ID transaksi (update/delete)"},
        "book": {"type": "string", "description": "Filter/ubah buku kas"},
        "type": {"type": "string", "enum": ["income", "expense"], "description": "Filter/ubah tipe transaksi"},
        "category": {"type": "string", "description": "Filter/ubah kategori"},
        "amount": {"type": "integer", "description": "Nominal baru (update)"},
        "note": {"type": "string", "description": "Catatan baru (update)"},
        "occurred_at": {"type": "string", "description": "Waktu transaksi baru ISO8601 (update)"},
        "period": {"type": "string", "enum": ["today", "week", "month", "all"], "description": "Periode list/summary"},
        "start_date": {"type": "string", "description": "Tanggal mulai YYYY-MM-DD (list/summary)"},
        "end_date": {"type": "string", "description": "Tanggal akhir YYYY-MM-DD inklusif (list/summary)"},
        "limit": {"type": "integer", "description": "Maksimum baris list (default 20)"},
        "name": {"type": "string", "description": "Nama baru untuk add_book / add_category"},
        "old_name": {"type": "string", "description": "Nama lama untuk rename_book / rename_category"},
        "new_name": {"type": "string", "description": "Nama baru untuk rename_book / rename_category"},
    },
    ["action"],
)
def _finance(args, pending_actions):
    ctx = get_tool_context()
    user_id = ctx.get("user_id")
    if not user_id:
        return {"error": "user_id tidak tersedia"}

    action = args["action"]

    if action == "settings":
        return ensure_default_settings(user_id)

    if action == "record":
        items = args.get("items") or []
        if not items:
            return {"error": "items wajib diisi minimal 1 transaksi"}
        first_time = get_settings(user_id) is None
        settings = ensure_default_settings(user_id)

        # scheduler/email tidak bisa bertanya ke user, jadi langsung ke buku utama
        all_email = all(it.get("source") == "email" for it in items)
        if len(settings["books"]) > 1 and settings.get("ask_book_on_ambiguous") and not all_email:
            if any(not (it.get("book") or "").strip() for it in items):
                return {
                    "error": f"User mengaktifkan konfirmasi buku kas. Tanyakan transaksi ini masuk ke buku mana: {settings['books']}.",
                }

        parsed = []
        explicit_book = True
        for it in items:
            row = dict(it)
            if not (row.get("book") or "").strip():
                explicit_book = False
            if row.get("occurred_at"):
                row["occurred_at"] = _parse_dt(row["occurred_at"])
            parsed.append(row)

        new_books, new_cats = find_unknown_names(settings, parsed)
        if new_books or new_cats:
            too_long = [n for n in new_books + [c for _, c in new_cats] if len(n) > MAX_NAME]
            if too_long:
                return {"error": f"Nama terlalu panjang (maks {MAX_NAME} karakter): {', '.join(too_long)}. Pakai nama lebih singkat."}
            token = stash_pending(user_id, {"kind": "tx", "items": parsed, "books": new_books, "cats": new_cats})
            names = ", ".join([f"buku {label(b)}" for b in new_books] + [f"kategori {label(c)}" for _, c in new_cats])
            buttons = [("➕ Buat & catat", f"fin:mk:{token}")]
            if all(t == "expense" for t, _ in new_cats):
                buttons.append(("📁 Catat ke default", f"fin:fb:{token}"))
            buttons.append(("❌ Batal", f"fin:no:{token}"))
            pending_actions.append({
                "label": f"{names} belum ada. Buat baru lalu catat?",
                "buttons": buttons,
                "reply": "Transaksi belum disimpan, menunggu konfirmasi:",
            })
            return {"needs_confirmation": True, "note": "Tombol konfirmasi sudah dikirim ke user. Jangan panggil tool finance lagi."}

        try:
            res = record_transactions(user_id, parsed)
        except ValueError as e:
            return {"error": str(e)}

        inserted = res["inserted"]
        lines = [format_tx(t) for t in inserted]
        if len(inserted) == 1 and not explicit_book and len(settings["books"]) > 1:
            tx = inserted[0]
            others = [b for b in settings["books"] if b != tx["book"]][:2]
            btns = [(f"↪️ Pindah ke {label(b)}", f"fin:tx_move:{tx['id']}:{b}") for b in others]
            btns.append(("🗑 Batalkan", f"fin:tx_del:{tx['id']}"))
            pending_actions.append({"label": "Salah buku? Koreksi:", "buttons": btns, "reply": "\n".join(lines)})

        out = {
            "ok": True,
            "inserted_count": len(inserted),
            "inserted": inserted,
            "skipped_duplicates": res["skipped"],
            "summary_lines": lines,
            "note": "Relay summary_lines apa adanya ke user (label buku wajib tampil).",
        }
        if first_time:
            out["first_time_note"] = "Pengaturan standar (buku Pribadi) dibuat otomatis. Beri tahu user singkat: ketik /keuangan untuk atur buku & kategori."
        return out

    if action == "list":
        start, end = _period_range(args.get("period"), args.get("start_date"), args.get("end_date"))
        rows = list_transactions(
            user_id,
            book=args.get("book"),
            tx_type=args.get("type"),
            category=args.get("category"),
            start=start,
            end=end,
            limit=int(args.get("limit") or 20),
        )
        return {"count": len(rows), "transactions": rows}

    if action == "summary":
        start, end = _period_range(args.get("period") or "month", args.get("start_date"), args.get("end_date"))
        if args.get("book"):
            return summarize_transactions(user_id, book=args["book"], start=start, end=end)
        books = ensure_default_settings(user_id)["books"]
        return {
            "per_buku": {b: summarize_transactions(user_id, book=b, start=start, end=end) for b in books},
            "note": "Saldo dihitung per buku kas. Jangan dijumlahkan antar buku kecuali user minta.",
        }

    if action == "update":
        tx_id = str(args.get("tx_id") or "").strip()
        if not tx_id:
            return {"error": "tx_id wajib diisi"}
        fields = {
            k: args[k]
            for k in ("book", "type", "amount", "category", "note")
            if k in args and args[k] is not None
        }
        if args.get("occurred_at"):
            fields["occurred_at"] = _parse_dt(args["occurred_at"])
        try:
            ok = update_transaction(tx_id, user_id, **fields)
        except ValueError as e:
            return {"error": str(e)}
        return {"ok": ok, "tx_id": tx_id}

    if action == "delete":
        tx_id = str(args.get("tx_id") or "").strip()
        if not tx_id:
            return {"error": "tx_id wajib diisi"}
        return {"ok": delete_transaction(tx_id, user_id), "tx_id": tx_id}

    if action == "add_book":
        ok, res = add_book(user_id, str(args.get("name") or ""))
        return {"ok": ok, "book" if ok else "error": res}

    if action == "add_category":
        tx_type = args.get("type")
        if tx_type not in ("income", "expense"):
            return {"error": "Field type ('income' atau 'expense') wajib diisi"}
        ok, res = add_category(user_id, tx_type, str(args.get("name") or ""))
        return {"ok": ok, "category" if ok else "error": res}

    if action in ("rename_book", "rename_category"):
        target = "book" if action == "rename_book" else "cat"
        tx_type = args.get("type")
        if target == "cat" and tx_type not in ("income", "expense"):
            return {"error": "Field type ('income' atau 'expense') wajib diisi"}
        old, new = str(args.get("old_name") or "").strip(), str(args.get("new_name") or "").strip()
        if not old or not new:
            return {"error": "old_name dan new_name wajib diisi"}
        token = stash_pending(user_id, {
            "kind": "rename", "target": target, "type": tx_type, "old": old, "new": new,
        })
        pending_actions.append({
            "label": f"Ganti nama {old} jadi {new}? Semua transaksi lama ikut diubah.",
            "buttons": [("✅ Ganti", f"fin:rn:{token}"), ("❌ Batal", f"fin:no:{token}")],
            "reply": "Konfirmasi ganti nama:",
        })
        return {"needs_confirmation": True, "note": "Tombol konfirmasi sudah dikirim ke user. Jangan panggil tool finance lagi."}

    return {"error": f"Aksi {action} tidak dikenal"}
