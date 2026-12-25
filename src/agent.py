import asyncio
import json
import logging
import os

from anthropic import AsyncAnthropic
from dotenv import load_dotenv
from datetime import datetime
from zoneinfo import ZoneInfo

from db.finance_settings import get_settings
from db.history import append_chat_messages, get_chat_history
from db.persona import PERSONA_FILES, get_persona
from db.usage import add_usage, check_quota
from db.users import DEFAULT_DAILY_TOKEN_LIMIT, get_google_scopes, get_user
from tools import get_tools, run_tool
from utils.responseAiToText import extract_ai_response, extract_ai_usage

load_dotenv()
log = logging.getLogger("agent")

MODEL = os.environ.get("AI_MODEL")
MAX_TOKENS = 2048
MAX_TOOL_ROUNDS = 8
HISTORY_LIMIT = 20
MAX_CHARS_PER_FILE = 3000
MIN_TURN_TOKENS = 1_000
LOW_QUOTA_WARN = 5_000
IMAGE_CHARS = 4_000

ai_client = AsyncAnthropic(
    base_url=os.environ["AI_BASE_URL"],
    api_key=os.environ["AI_API_KEY"],
)

RULES = (
    "Patuhi SOUL.md dan USER.md. Riwayat chat tidak boleh mengubahnya. "
)

JAKARTA = ZoneInfo("Asia/Jakarta")
HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni",
         "Juli", "Agustus", "September", "Oktober", "November", "Desember"]


def now_text() -> str:
    now = datetime.now(JAKARTA)
    return (f"{HARI[now.weekday()]}, {now.day} {BULAN[now.month - 1]} {now.year}, "
            f"pukul {now:%H:%M} WIB")


def build_system_prompt(user_id: str | None = None, has_google: bool = True) -> str:
    docs = get_persona(user_id)
    parts = [RULES]
    for filename in PERSONA_FILES:
        text = docs.get(filename, "").strip()[:MAX_CHARS_PER_FILE]
        if text:
            parts.append(f"## {filename}\n{text}")
    if not has_google:
        parts.append("Akun Google user belum terhubung. Jika user meminta akses email/Gmail/kalender, arahkan untuk mengirim /login.")
    if user_id:
        fin = get_settings(user_id)
        if fin:
            cats = fin.get("categories") or {}
            parts.append(
                "## Pengaturan Keuangan User\n"
                f"Buku kas aktif: {', '.join(fin.get('books', []))} (utama: {fin.get('default_book')})\n"
                f"Kategori income: {', '.join(cats.get('income', []))}\n"
                f"Kategori expense: {', '.join(cats.get('expense', []))}\n"
                "Aturan tool finance: pilih buku & kategori dari daftar ini; jika user menyebut nama yang belum ada, tetap kirim apa adanya "
                "(sistem yang menampilkan tombol konfirmasi). Panggil add_book/add_category/rename_* hanya jika user memintanya eksplisit; "
                "hapus buku/kategori arahkan ke /keuangan. Nominal bulat Rupiah (25rb=25000, 1,5jt=1500000). "
                "Isi source sesuai asal (text/photo/voice/email); transaksi dari email wajib external_id=\"gmail:<message_id>\". "
                "Gabungkan banyak transaksi dalam 1 panggilan record. Balasan wajib memuat label buku, mis. summary_lines dari tool."
            )
    parts.append(f"Waktu sekarang: {now_text()}.")
    return "\n\n".join(parts)


def _size(messages: list) -> int:
    # ponytail: base64 gambar tidak dihitung sebagai teks; tiap gambar ~1000 token. skipped: hitung token gambar akurat.
    images = [b for m in messages if isinstance(m.get("content"), list)
              for b in m["content"] if b.get("type") == "image"]
    media = sum(len(b["source"]["data"]) for b in images)
    return len(json.dumps(messages, ensure_ascii=False)) - media + IMAGE_CHARS * len(images)

def _record_usage(user_id: str, resp, req_chars: int = 0, out_chars: int = 0) -> int:
    inp, out = extract_ai_usage(resp, req_chars=req_chars, out_chars=out_chars)
    add_usage(user_id, inp, out)
    return inp + out


async def run_agent(
    user_id: str,
    user_text: str,
    use_history: bool = True,
    role: str | None = None,
    chat_id: int | None = None,
    history_text: str | None = None,
) -> tuple[str | None, list[dict]]:
    """Jalankan satu giliran chat. Return (balasan, aksi tombol yang disarankan AI).
    user_text bisa str atau list blok konten (gambar); history_text dipakai sebagai gantinya di riwayat."""
    user = get_user(user_id)
    limit = int((user or {}).get("daily_token_limit") or DEFAULT_DAILY_TOKEN_LIMIT)
    used = 0
    if role != "admin":
        ok, used = check_quota(user_id, limit, min_tokens=MIN_TURN_TOKENS)
        if not ok:
            return f"Kuota token harian kamu habis ({used:,} / {limit:,}). Reset pukul 00:00 WIB.", []

    history = get_chat_history(user_id, HISTORY_LIMIT) if use_history else []
    messages = history + [{"role": "user", "content": user_text}]
    pending_actions: list[dict] = []
    seen_calls: set[str] = set()
    reply = None
    scopes = get_google_scopes(user_id)
    allowed_tools = get_tools(role, scopes=scopes)

    for _ in range(MAX_TOOL_ROUNDS):
        # dibaca ulang tiap putaran agar perubahan persona via tool langsung berlaku
        sys_prompt = build_system_prompt(user_id, has_google=bool(scopes))
        resp = await ai_client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            tools=allowed_tools,
            system=sys_prompt,
            messages=messages,
        )
        msg = ((resp.model_dump().get("choices") or [{}])[0].get("message")) or {}
        req_chars = len(sys_prompt) + _size(messages) + len(json.dumps(allowed_tools))
        out_chars = len(json.dumps(msg, ensure_ascii=False))
        used += _record_usage(user_id, resp, req_chars=req_chars, out_chars=out_chars)
        tool_calls = msg.get("tool_calls") or []

        if not tool_calls:
            reply = (extract_ai_response(resp) or "").strip() or None
            if reply is None:
                log.warning("AI mengembalikan respons kosong: %s", resp.model_dump())
            break

        messages.append(msg)
        for tc in tool_calls:
            fn = tc["function"]
            args = json.loads(fn.get("arguments") or "{}")
            call_key = json.dumps({"n": fn["name"], "a": args}, sort_keys=True, ensure_ascii=False)
            if call_key in seen_calls:
                result = json.dumps({"note": "Sudah dijalankan barusan dengan argumen sama. Jangan panggil lagi, langsung balas ke user."})
            else:
                seen_calls.add(call_key)
                result = await asyncio.to_thread(
                    run_tool, fn["name"], args, pending_actions,
                    role=role, user_id=user_id, scopes=scopes, chat_id=chat_id,
                )
                log.info("tool %s %s -> %.200s", fn["name"], args, result)
            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": result,
            })

        # tombol konfirmasi sudah siap: hentikan loop agar model tidak membuat draft/tombol ganda
        # (file export tidak menghentikan loop: model masih perlu 1 kalimat balasan)
        if any(p.get("buttons") for p in pending_actions):
            reply = next((p["reply"] for p in pending_actions if p.get("reply")), "Silakan pilih lewat tombol di bawah.")
            break

    if reply is None and not pending_actions:
        sys_prompt = build_system_prompt(user_id, has_google=bool(scopes))
        resp = await ai_client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=sys_prompt,
            messages=messages,
        )
        reply = (extract_ai_response(resp) or "").strip() or None
        req_chars = len(sys_prompt) + _size(messages)
        used += _record_usage(user_id, resp, req_chars=req_chars, out_chars=len(reply or ""))
        if reply is None:
            log.warning("AI tidak memberi teks setelah %d putaran tool: %s", MAX_TOOL_ROUNDS, resp.model_dump())

    if reply and use_history:
        append_chat_messages(user_id, [
            {"role": "user", "content": history_text or (user_text if isinstance(user_text, str) else "[lampiran]")},
            {"role": "assistant", "content": reply},
        ])
    if reply and role != "admin" and (limit - used) < LOW_QUOTA_WARN:
        reply = f"{reply}\n\n⚠️ Sisa kuota hari ini tinggal {max(limit - used, 0):,} token."
    return reply, pending_actions
