import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from anthropic import Anthropic

from db.finance_settings import LOCKED_EXPENSE_CATEGORY, ensure_default_settings, normalize_key
from db.transactions import _col as _tx_col
from db.transactions import _user_ref, record_transactions, summarize_transactions
from db.db import get_db
from db.usage import add_usage, check_quota
from db.users import DEFAULT_DAILY_TOKEN_LIMIT, get_user
from tools import get_tool_context, require_scope, tool
from tools.finance import label, rp, stash_pending
from tools.email import _api, _extract_text, _headers_map
from utils.responseAiToText import extract_ai_response, extract_ai_usage

log = logging.getLogger(__name__)

_WIB = ZoneInfo("Asia/Jakarta")
_MODEL = os.environ.get("AI_MODEL")
_DEFAULT_QUERY = (
    "transaksi OR mutasi OR transfer OR payment OR qris OR tagihan OR invoice OR debit OR kredit OR berhasil"
)
_NOISE_RE = re.compile(
    r"\b(tidak berhasil|gagal|failed|dibatalkan|cancelled|canceled|otp|kode verifikasi|verification code)\b",
    re.IGNORECASE,
)
_AMOUNT_RE = re.compile(
    r"(?:total\s+payment|total\s+pembayaran|amount|nominal|jumlah)\s*[:\-]?\s*(?:IDR|Rp\.?)\s*([\d.,]+)",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"(?:transaction\s+date|tanggal\s+transaksi|date|waktu)\s*[:\-]?\s*(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}(?:\s+\d{2}:\d{2}(?::\d{2})?)?)",
    re.IGNORECASE,
)
_TYPE_RE = re.compile(
    r"(?:transaction\s+type|transfer\s+type|jenis\s+transaksi)\s*[:\-]?\s*(.+)",
    re.IGNORECASE,
)
_MERCHANT_RE = re.compile(
    r"(?:merchant|beneficiary(?:\s+name)?|penerima|tujuan)\s*[:\-]?\s*(.+)",
    re.IGNORECASE,
)
_TOPUP_RE = re.compile(r"\b(top[\s-]?up|isi saldo)\b", re.IGNORECASE)
# kata kunci merchant -> kategori default; dipakai hanya jika kategorinya ada di pengaturan user
_CATEGORY_HINTS = {
    "makan_minum": ("kopi", "coffee", "resto", "warung", "cafe", "bakery", "gofood", "grabfood", "shopeefood", "makan", "bakso", "kfc", "mcd"),
    "transportasi": ("gojek", "grab", "krl", "mrt", "tol", "parkir", "pertamina", "spbu", "transjakarta", "kai", "tiket"),
    "pulsa": ("telkomsel", "indosat", "axis", "smartfren", "pulsa", "paket data", "token listrik", "pln"),
    "belanja": ("indomaret", "alfamart", "tokopedia", "shopee", "lazada", "blibli", "supermarket", "mart"),
    "hiburan": ("netflix", "spotify", "steam", "cinema", "cgv", "xxi", "youtube", "disney"),
    "kesehatan": ("apotek", "klinik", "farma", "dokter", "rumah sakit", "halodoc"),
}
_BATCH_SIZE = 12
_MAX_BODY_CHARS = 1000
_MAX_EMAILS = 1000
_MAX_NEW_PER_RUN = 100  # email baru yang dibaca per panggilan; sisanya lewat "lanjut"
_MAX_LLM_BATCHES = 5
_MIN_BATCH_TOKENS = 4_000


def _parse_amount_idr(raw: str) -> int:
    s = raw.strip()
    # "50,000.00" atau "1.500.000,00" -> buang 2 digit desimal di akhir
    if re.search(r"[.,]\d{2}$", s):
        s = s[:-3]
    digits = re.sub(r"\D", "", s)
    return int(digits) if digits else 0


def _guess_category(note: str, valid: list[str]) -> str:
    low = note.lower()
    for cat, words in _CATEGORY_HINTS.items():
        if cat in valid and any(w in low for w in words):
            return cat
    return LOCKED_EXPENSE_CATEGORY

def _seen_ids(user_id: str, ids: list[str]) -> set[str]:
    if not ids:
        return set()
    return set(get_db()["email_scans"].distinct("msg_id", {"user_id": _user_ref(user_id), "msg_id": {"$in": ids}}))

def _mark_seen(user_id: str, ids: list[str]) -> None:
    uref = _user_ref(user_id)
    for mid in ids:
        get_db()["email_scans"].update_one({"user_id": uref, "msg_id": mid}, {"$set": {"seen_at": datetime.now(_WIB)}}, upsert=True)

def _parse_dt(raw: str) -> datetime | None:
    s = " ".join(raw.strip().split())
    for fmt in ("%d %b %Y %H:%M:%S", "%d %b %Y %H:%M", "%d %B %Y %H:%M:%S", "%d %b %Y"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=_WIB)
        except ValueError:
            continue
    return None


def _is_noise(subject: str, body: str) -> bool:
    return bool(_NOISE_RE.search(f"{subject}\n{body[:400]}"))


def _parse_bca_journal(msg_id: str, subject: str, sender: str, body: str, default_book: str, expense_cats: list[str] | None = None) -> dict | None:
    """Parser deterministik (0 token) untuk notifikasi transaksi standar BCA/myBCA."""
    if "bca" not in sender.lower() and "bca" not in subject.lower():
        return None
    if "successful" not in body.lower() and "berhasil" not in body.lower():
        return None

    amt_m = _AMOUNT_RE.search(body)
    if not amt_m:
        return None
    amount = _parse_amount_idr(amt_m.group(1))
    if amount <= 0:
        return None

    tx_type = "income" if re.search(r"\b(credit|masuk|terima|incoming)\b", body, re.IGNORECASE) else "expense"
    dt_m = _DATE_RE.search(body)
    occurred_at = _parse_dt(dt_m.group(1)) if dt_m else None
    kind_m = _TYPE_RE.search(body)
    merch_m = _MERCHANT_RE.search(body)
    note_parts = [p.group(1).strip() for p in (kind_m, merch_m) if p]
    note = " - ".join(note_parts)[:120] if note_parts else subject[:120]

    return {
        "type": tx_type,
        "amount": amount,
        "category": _guess_category(note, expense_cats or []) if tx_type == "expense" else "omset",
        "book": default_book,
        "note": note,
        "source": "email",
        "external_id": f"gmail:{msg_id}",
        **({"occurred_at": occurred_at} if occurred_at else {}),
    }


def _header_dt(date_str: str) -> datetime | None:
    try:
        return parsedate_to_datetime(date_str).astimezone(_WIB)
    except (TypeError, ValueError):
        return None

def _drop_manual_dups(user_id: str, items: list[dict], start: datetime, end: datetime) -> tuple[list[dict], int]:
    """Buang item email yang sudah dicatat manual (teks/foto/voice): tipe & nominal sama, selisih waktu <= 1 hari.
    Tiap catatan manual hanya 'dipakai' sekali agar 2 belanja kembar asli tidak ikut terbuang."""
    manual = [
        (d["type"], d["amount"], d["occurred_at"].replace(tzinfo=d["occurred_at"].tzinfo or timezone.utc))
        for d in _tx_col().find({
            "user_id": _user_ref(user_id),
            "external_id": {"$not": {"$regex": "^gmail:"}},
            "occurred_at": {"$gte": start - timedelta(days=1), "$lt": end + timedelta(days=1)},
        })
    ]
    kept: list[dict] = []
    dropped = 0
    for it in items:
        when = it["occurred_at"]
        hit = next((m for m in manual if m[0] == it["type"] and m[1] == it["amount"] and abs(m[2] - when) <= timedelta(days=1)), None)
        if hit:
            manual.remove(hit)
            dropped += 1
        else:
            kept.append(it)
    return kept, dropped

def _extract_batch_llm(user_id: str, batch: list[dict], settings: dict) -> list[dict]:
    """Ekstrak transaksi dari batch email lewat 1 panggilan LLM dengan output JSON ringkas."""
    if not batch:
        return []
    cats = settings.get("categories") or {}
    income_cats = cats.get("income", ["gaji", "omset", "hadiah"])
    expense_cats = cats.get("expense", [LOCKED_EXPENSE_CATEGORY])
    default_book = settings.get("default_book", "pribadi")

    prompt = (
        "Ekstrak transaksi keuangan yang BERHASIL dari daftar email berikut.\n"
        "Abaikan email promo, OTP, tagihan belum dibayar, transaksi gagal, top-up/isi saldo e-wallet, "
        "dan transaksi bermata uang selain IDR (jangan dikonversi).\n"
        f"Kategori income valid: {', '.join(income_cats)}.\n"
        f"Kategori expense valid: {', '.join(expense_cats)}.\n"
        "Kembalikan HANYA JSON array (tanpa markdown/penjelasan) berisi objek:\n"
        '[{"id":"<id_email>","type":"income|expense","amount":<int_rupiah>,'
        '"category":"<kategori_valid>","note":"<singkat>","occurred_at":"<ISO8601_WIB_opsional>"}]\n'
        "Jika tidak ada transaksi valid, kembalikan [].\n\n"
        f"DATA EMAIL:\n{json.dumps(batch, ensure_ascii=False)}"
    )

    client = Anthropic(
        api_key=os.getenv("AI_API_KEY"),
        base_url=os.getenv("AI_BASE_URL"),
    )
    resp = client.messages.create(
        model=_MODEL,
        max_tokens=1500,
        messages=[{"role": "user", "content": prompt}],
    )
    inp, out = extract_ai_usage(resp, req_chars=len(prompt), out_chars=300)
    add_usage(user_id, inp, out)

    raw = (extract_ai_response(resp) or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    if not raw:
        return []

    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        return []

    valid_income = set(income_cats)
    valid_expense = set(expense_cats)
    items: list[dict] = []
    for row in parsed:
        if not isinstance(row, dict):
            continue
        msg_id = str(row.get("id") or "").strip()
        tx_type = row.get("type")
        if not msg_id or tx_type not in ("income", "expense"):
            continue
        try:
            amount = int(row.get("amount") or 0)
        except (TypeError, ValueError):
            continue
        if amount <= 0:
            continue

        cat = normalize_key(str(row.get("category") or ""))
        if tx_type == "expense" and cat not in valid_expense:
            cat = LOCKED_EXPENSE_CATEGORY if LOCKED_EXPENSE_CATEGORY in valid_expense else expense_cats[0]
        elif tx_type == "income" and cat not in valid_income:
            cat = income_cats[0]

        occurred_at = None
        if row.get("occurred_at"):
            try:
                dt = datetime.fromisoformat(str(row["occurred_at"]).strip())
                occurred_at = dt.replace(tzinfo=_WIB) if dt.tzinfo is None else dt
            except ValueError:
                occurred_at = None

        items.append({
            "type": tx_type,
            "amount": amount,
            "category": cat,
            "book": default_book,
            "note": str(row.get("note") or "")[:120],
            "source": "email",
            "external_id": f"gmail:{msg_id}",
            **({"occurred_at": occurred_at} if occurred_at else {}),
        })
    return items


def _fetch_message_ids(query: str, max_emails: int, user_id: str) -> list[str]:
    ids: list[str] = []
    page_token: str | None = None
    while len(ids) < max_emails:
        params: dict[str, str | int] = {"q": query, "maxResults": min(100, max_emails - len(ids))}
        if page_token:
            params["pageToken"] = page_token
        res = _api("GET", "/messages", params=params, user_id=user_id) or {}
        for ref in res.get("messages", []):
            if ref.get("id"):
                ids.append(ref["id"])
        page_token = res.get("nextPageToken")
        if not page_token:
            break
    return ids


def format_progress(res: dict, n: int) -> str:
    rec = res["recap"]
    return (
        f"📬 Putaran {n}: {res['newly_inserted']} transaksi baru dicatat, {res['processed_now']} email diproses.\n"
        f"Sisa {res['remaining_emails']} email belum dipindai ({res['period']}).\n"
        f"Rekap sementara: masuk {rp(rec['total_income'])}, keluar {rp(rec['total_expense'])}, saldo {rp(rec['balance'])}."
    )

def format_final(res: dict, rounds: int) -> str:
    rec = res["recap"]
    lines = [f"✅ Pemindaian selesai ({rounds} putaran, {res['period']}).",
             f"Pemasukan: {rp(rec['total_income'])}", f"Pengeluaran: {rp(rec['total_expense'])}", f"Saldo: {rp(rec['balance'])}"]
    for t, name in (("income", "Pemasukan"), ("expense", "Pengeluaran")):
        cats = rec["by_category"].get(t) or {}
        if cats:
            lines.append(f"\n{name} per kategori:")
            lines += [f"• {label(c)}: {rp(a)}" for c, a in cats.items()]
    return "\n".join(lines)

def continue_action(user_id: str, params: dict, remaining: int, text: str) -> dict:
    token = stash_pending(user_id, {"kind": "email_scan", **params})
    return {
        "label": f"Masih ada {remaining} email. Lanjutkan?",
        "buttons": [("▶️ Lanjut 100", f"efin:one:{token}"), ("⏩ Lanjut sampai selesai", f"efin:all:{token}")],
        "reply": text,
    }

def scan_email_finance(user_id: str, role: str | None, start_dt: datetime, end_dt: datetime, query: str, max_emails: int) -> dict:
    """Satu putaran pindai (maks _MAX_NEW_PER_RUN email baru). Sinkron; tidak bergantung tool context."""
    gmail_q = f"after:{start_dt:%Y/%m/%d} before:{end_dt:%Y/%m/%d} ({query})"
    all_ids = _fetch_message_ids(gmail_q, max_emails, user_id)
    ext_candidates = [f"gmail:{mid}" for mid in all_ids]
    existing_ext = set(
        _tx_col().distinct("external_id", {"user_id": _user_ref(user_id), "external_id": {"$in": ext_candidates}})
    ) if ext_candidates else set()
    seen = _seen_ids(user_id, all_ids)
    todo_ids = [mid for mid in all_ids if f"gmail:{mid}" not in existing_ext and mid not in seen]
    new_ids = todo_ids[:_MAX_NEW_PER_RUN]
    done_ids: list[str] = []  # email yang tuntas diproses -> tidak dibaca ulang di scan berikutnya

    settings = ensure_default_settings(user_id)
    default_book = settings.get("default_book", "pribadi")

    tx_items: list[dict] = []
    llm_queue: list[dict] = []
    skipped_noise = 0
    skipped_internal = 0
    parsed_regex = 0
    mail_dates: dict[str, datetime] = {}

    for mid in new_ids:
        msg = _api("GET", f"/messages/{quote(mid, safe='')}", params={"format": "full"}, user_id=user_id) or {}
        payload = msg.get("payload", {})
        hdrs = _headers_map(payload)
        subject = hdrs.get("subject", "")
        sender = hdrs.get("from", "")
        date_str = hdrs.get("date", "")
        body = (_extract_text(payload) or msg.get("snippet", "")).strip()
        if dt := _header_dt(date_str):
            mail_dates[mid] = dt

        if _is_noise(subject, body):
            skipped_noise += 1
            done_ids.append(mid)
            continue
        if _TOPUP_RE.search(f"{subject}\n{body[:600]}"):
            skipped_internal += 1  # top-up e-wallet: pengeluarannya dicatat dari email pembayaran, bukan dari top-up
            done_ids.append(mid)
            continue

        parsed = _parse_bca_journal(mid, subject, sender, body, default_book, settings["categories"].get("expense", []))
        if parsed:
            tx_items.append(parsed)
            parsed_regex += 1
            done_ids.append(mid)
        else:
            llm_queue.append({
                "id": mid,
                "from": sender[:80],
                "subject": subject[:120],
                "date": date_str[:40],
                "body": body[:_MAX_BODY_CHARS],
            })

    parsed_ai = 0
    quota_stopped = False
    limit = int((get_user(user_id) or {}).get("daily_token_limit") or DEFAULT_DAILY_TOKEN_LIMIT)
    for n, i in enumerate(range(0, len(llm_queue), _BATCH_SIZE)):
        if n >= _MAX_LLM_BATCHES:
            break
        if role != "admin" and not check_quota(user_id, limit, min_tokens=_MIN_BATCH_TOKENS)[0]:
            quota_stopped = True
            break
        chunk = llm_queue[i : i + _BATCH_SIZE]
        try:
            ai_items = _extract_batch_llm(user_id, chunk, settings)
        except Exception as e:
            log.warning("gagal ekstrak batch LLM email finance: %s", e)
            continue
        tx_items.extend(ai_items)
        parsed_ai += len(ai_items)
        done_ids.extend(c["id"] for c in chunk)

    # tanggal tak terbaca -> pakai header Date email, bukan "sekarang"; email tanpa tanggal valid dilewati
    dated: list[dict] = []
    for it in tx_items:
        it.setdefault("occurred_at", mail_dates.get(it["external_id"].removeprefix("gmail:")))
        if it["occurred_at"] is not None:
            dated.append(it)
    undated = len(tx_items) - len(dated)
    tx_items, skipped_manual = _drop_manual_dups(user_id, dated, start_dt, end_dt)

    inserted_count = 0
    skipped_dup = 0
    if tx_items:
        res = record_transactions(user_id, tx_items)
        inserted_count = len(res["inserted"])
        skipped_dup = len(res["skipped"])

    _mark_seen(user_id, done_ids)
    remaining = len(todo_ids) - len(done_ids)

    recap = summarize_transactions(user_id, start=start_dt, end=end_dt)
    return {
        "period": f"{start_dt:%Y-%m-%d} s/d {(end_dt - timedelta(days=1)):%Y-%m-%d}",
        "scanned_emails": len(all_ids),
        "already_recorded": len(existing_ext),
        "skipped_noise": skipped_noise,
        "skipped_internal_topup": skipped_internal,
        "parsed_regex": parsed_regex,
        "parsed_ai": parsed_ai,
        "newly_inserted": inserted_count,
        "skipped_duplicate": skipped_dup,
        "skipped_manual_duplicate": skipped_manual,
        "skipped_undated": undated,
        "remaining_emails": remaining,
        "processed_now": len(done_ids),
        "quota_stopped": quota_stopped,
        "recap": recap,
    }

@tool(
    "email_finance_recap",
    "Pindai email transaksi keuangan dalam rentang bulan/tanggal tertentu (default 12 bulan terakhir), "
    "catat otomatis transaksi baru ke buku kas (anti-dobel via gmail:<id> dan transaksi manual yang sama), dan kembalikan rekap akurat dari database.",
    {
        "months": {"type": "integer", "description": "Jumlah bulan terakhir yang dipindai (default 12, maks 24)"},
        "start_date": {"type": "string", "description": "Tanggal mulai YYYY-MM-DD (opsional, menimpa months)"},
        "end_date": {"type": "string", "description": "Tanggal akhir YYYY-MM-DD inklusif (opsional)"},
        "query": {"type": "string", "description": "Filter kata kunci Gmail tambahan (opsional)"},
        "max_emails": {"type": "integer", "description": "Batas maksimum email dipindai (default 500, maks 1000)"},
    },
)
def _email_finance_recap(args, pending_actions):
    ctx = get_tool_context()
    user_id = ctx.get("user_id")
    if not user_id:
        return {"error": "user_id tidak tersedia"}
    if err := require_scope(pending_actions, "gmail"):
        return err

    now = datetime.now(_WIB)
    if args.get("start_date"):
        start_dt = datetime.fromisoformat(args["start_date"].strip()).replace(tzinfo=_WIB)
    else:
        months = max(1, min(int(args.get("months") or 12), 24))
        start_dt = (now - timedelta(days=30 * months)).replace(hour=0, minute=0, second=0, microsecond=0)

    if args.get("end_date"):
        end_dt = datetime.fromisoformat(args["end_date"].strip()).replace(tzinfo=_WIB) + timedelta(days=1)
    else:
        end_dt = now + timedelta(days=1)

    kw = (args.get("query") or "").strip() or _DEFAULT_QUERY
    max_emails = max(1, min(int(args.get("max_emails") or 500), _MAX_EMAILS))
    role = ctx.get("role")

    res = scan_email_finance(user_id, role, start_dt, end_dt, kw, max_emails)
    remaining = res["remaining_emails"]
    if remaining > 0 and res["processed_now"] > 0:
        params = {"start_dt": start_dt, "end_dt": end_dt, "query": kw, "max_emails": max_emails, "round": 1}
        pending_actions.append(continue_action(user_id, params, remaining, format_progress(res, 1)))
        return {**res, "note": "Tombol lanjut sudah dikirim ke user. Jangan panggil tool lagi."}
    return {
        **res,
        "note": "Rekap dihitung langsung dari database. Sampaikan ringkasan pemasukan, pengeluaran, saldo, dan rincian per kategori ke user. "
        + ("Sisa email tidak bisa diproses sekarang" + (" (kuota token hampir habis)" if res["quota_stopped"] else "") + f": {remaining} email; rekap belum final. "
           if remaining > 0 else "Pemindaian selesai. ")
        + "Email PDF/gambar dan mata uang selain IDR tidak terbaca.",
    }
