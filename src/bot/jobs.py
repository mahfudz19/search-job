import asyncio
import logging
from typing import Awaitable, Callable

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, ExtBot

from bot.auth import get_user_id, is_allowed_chat, require_auth
from bot.chat import reply
from db.profile import get_profile
from get_job.scoring_client import PendingDetailsError, score_jobs, list_scored_jobs
from get_job.scraping_client import trigger_search, wait_run
from get_job.scraping_detail_client import trigger_details
from tools.finance import take_pending

log = logging.getLogger(__name__)
_BATCH_SIZE = 10
_MAX_BATCHES = 20  # pengaman loop detail; sisanya dilanjutkan lewat tombol
_SCORE_TRIES = 3
_SCORE_RETRY_GAP = 15.0
_BUSY = "⏳ Sistem sedang melayani permintaan lain. Coba lagi dalam beberapa menit."
_ERR = "⚠️ Terjadi kendala teknis. Coba lagi nanti."
_STAGE_TEXT = {"pencarian": "mencari lowongan", "detail": "mengambil detail lowongan", "skor": "menghitung kecocokan"}

_active: dict[str, str] = {}  # user_id -> tahap yang sedang berjalan; cegah proses ganda per user

def _claim(user_id: str, stage: str) -> bool:
    if user_id in _active:
        return False
    _active[user_id] = stage
    return True

def active_stage(user_id: str) -> str | None:
    return _active.get(user_id)

def busy_text(user_id: str) -> str:
    return f"⏳ Permintaanmu masih diproses ({_STAGE_TEXT.get(_active.get(user_id), 'berjalan')}). Hasil akan dikirim di chat ini."

class _Progress:
    """Satu pesan progres yang di-edit. `end` mengirim pesan baru agar user dapat notifikasi."""

    def __init__(self, bot: ExtBot[None], chat_id: int):
        self.bot, self.chat_id, self.msg, self.head = bot, chat_id, None, ""

    async def set(self, text: str) -> None:
        text = self.head + text
        if self.msg is not None:
            try:
                await self.msg.edit_text(text)
                return
            except BadRequest as e:
                if "not modified" in str(e).lower():
                    return
        self.msg = await self.bot.send_message(chat_id=self.chat_id, text=text)

    async def end(self, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
        await self.bot.send_message(chat_id=self.chat_id, text=text, reply_markup=markup)

def _continue_kb(remaining: int | None, with_close: bool = True) -> InlineKeyboardMarkup:
    label = f"▶️ Lanjut ({min(remaining, _BATCH_SIZE)})" if remaining else "▶️ Coba lagi"
    buttons = [InlineKeyboardButton(label, callback_data="jobdet:next")]
    if with_close:
        buttons.append(InlineKeyboardButton("🏁 Selesai", callback_data="jobdet:done"))
    return InlineKeyboardMarkup([buttons])

_RETRY_SCORE_KB = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Coba lagi", callback_data="jobdet:score")]])

async def _run(bot: ExtBot[None], chat_id: int, user_id: str, work: Callable[[_Progress], Awaitable[None]]) -> None:
    p = _Progress(bot, chat_id)
    try:
        await work(p)
    except Exception as e:
        log.exception("proses job user %s terhenti: %s", user_id, e)
        await p.end(_ERR)
    finally:
        _active.pop(user_id, None)

async def _score_step(p: _Progress, user_id: str) -> None:
    """Stage 3. Retry singkat jika server sibuk (409)."""
    _active[user_id] = "skor"
    profile = await asyncio.to_thread(get_profile, user_id)
    if not profile:
        await p.end("⚠️ Profilmu belum ada. Kirim CV (PDF atau DOCX) dulu (ketik /cv untuk panduan isinya), lalu coba lagi.")
        return

    await p.set("⏳ Langkah 3 dari 3: menghitung kecocokan lowongan dengan profilmu...")
    for attempt in range(1, _SCORE_TRIES + 1):
        try:
            res = await score_jobs(user_id, profile)
            break
        except PendingDetailsError as e:
            await p.end(
                f"⚠️ Masih ada {e.remaining_pending} lowongan yang detailnya belum diambil. Tekan Lanjut untuk mengambilnya dulu.",
                _continue_kb(e.remaining_pending, with_close=False),
            )
            return
        except RuntimeError as e:  # 409 detail/antrean masih berjalan
            log.warning("score user %s sibuk (percobaan %s): %s", user_id, attempt, e)
            if attempt == _SCORE_TRIES:
                await p.end("⏳ Sistem masih sibuk. Tekan tombol di bawah untuk mencoba lagi.", _RETRY_SCORE_KB)
                return
            await p.set(f"⏳ Langkah 3 dari 3: sistem sibuk, mencoba lagi ({attempt}/{_SCORE_TRIES - 1})...")
            await asyncio.sleep(_SCORE_RETRY_GAP)
        except ValueError as e:  # 400 profil kurang lengkap / 503 ML belum terpasang
            log.warning("score user %s ditolak: %s", user_id, e)
            await p.end("⚠️ Kecocokan belum bisa dihitung. Pastikan CV sudah diunggah, atau coba lagi nanti.")
            return

    count = res.get("count", 0)
    if count == 0:
        await p.set("✅ Langkah 3 selesai.")
        await p.end("✅ Tidak ada lowongan baru yang perlu dihitung kecocokannya.")
        return

    top = "\n".join(f"• {j['score'] * 100:.0f}% | {j.get('title')} - {j.get('company')}" for j in (res.get("top") or [])[:5])
    await p.set("✅ Langkah 3 selesai.")
    await p.end(
        f"✅ Selesai! {count} lowongan sudah dihitung kecocokannya.\n\nPaling cocok untukmu:\n{top}\n\n"
        "Ketik /lowongan untuk melihat daftar dan cara melamar."
    )

async def _detail_loop(p: _Progress, user_id: str) -> None:
    """Stage 2: ulangi batch sampai pending habis, lalu lanjut scoring. Berhenti jika rate limit / tanpa kemajuan."""
    _active[user_id] = "detail"
    done_t = failed_t = 0
    remaining: int | None = None

    for _ in range(_MAX_BATCHES):
        sisa = "" if remaining is None else f", {remaining} lagi menunggu"
        await p.set(f"⏳ Langkah 2 dari 3: mengambil detail lowongan ({done_t} selesai{sisa})...")
        try:
            started = await trigger_details(user_id=user_id, limit=_BATCH_SIZE)
        except RuntimeError as e:  # 409 antrean dipakai proses lain
            log.warning("detail user %s sibuk: %s", user_id, e)
            await p.end(f"{_BUSY} Tekan tombol untuk mencoba lagi.", _continue_kb(remaining))
            return
        run = await wait_run(started["run_id"], interval=5.0, timeout=300.0)
        if run.get("status") == "failed":
            log.warning("batch detail gagal: %s", run.get("error"))
            await p.end(f"{_ERR} Tekan tombol untuk mencoba lagi.", _continue_kb(remaining))
            return

        r = run.get("result") or {}
        done, failed, remaining = r.get("done", 0), r.get("failed", 0), r.get("remaining_pending", 0)
        done_t, failed_t = done_t + done, failed_t + failed
        stopped = r.get("stopped", False) or run.get("status") == "partial"

        if remaining == 0:
            skip = f" ({failed_t} tidak bisa diambil dan dilewati)" if failed_t else ""
            p.head += f"✅ Langkah 2 selesai: {done_t} detail lowongan berhasil diambil{skip}.\n"
            await _score_step(p, user_id)
            return
        if stopped or done + failed == 0:
            if stopped:
                why = "⏸ LinkedIn sedang membatasi permintaan, jadi pengambilan dijeda sementara."
            else:
                why = "⏸ Belum ada detail yang bisa diambil saat ini."
            await p.end(
                f"{why}\n{done_t} lowongan sudah diambil, {remaining} masih menunggu. Tekan Lanjut beberapa menit lagi.",
                _continue_kb(remaining),
            )
            return

    await p.end(
        f"⏸ Sudah {_MAX_BATCHES} batch diambil sekali jalan. {remaining} lowongan masih menunggu. Tekan Lanjut untuk melanjutkan.",
        _continue_kb(remaining),
    )

async def _search_flow(p: _Progress, user_id: str, run_id: str) -> None:
    """Stage 1 -> otomatis lanjut Stage 2 (jika ada pending) atau Stage 3."""
    await p.set("🔎 Langkah 1 dari 3: mencari lowongan baru di LinkedIn...")
    run = await wait_run(run_id, interval=5.0, timeout=300.0)
    if run.get("status") == "failed":
        log.warning("pencarian gagal: %s", run.get("error"))
        await p.end(f"{_ERR} Coba /lowongan_baru lagi nanti.")
        return

    r = run.get("result") or {}
    pending = r.get("pending_details", 0)
    baru = r.get("upserted_user", 0)
    p.head = (
        f"✅ Langkah 1 selesai: {baru} lowongan baru untukmu.\n"
        if baru
        else "✅ Langkah 1 selesai: belum ada lowongan baru.\n"
    )
    if pending:
        await _detail_loop(p, user_id)
    else:
        await _score_step(p, user_id)

async def _start_search(application: Application, chat_id: int, user_id: str, location: str, say: Callable[[str], Awaitable]) -> None:
    """Mulai pencarian + alur lanjutannya di background. Semua balasan lewat `say`."""
    if not _claim(user_id, "pencarian"):
        await say(busy_text(user_id))
        return

    launched = False
    try:
        profile = await asyncio.to_thread(get_profile, user_id)
        keywords = (profile or {}).get("search_keywords") or []
        if not keywords:
            await say("⚠️ Kamu belum punya kata kunci pencarian. Kirim CV dulu (PDF atau DOCX; ketik /cv untuk panduan isinya), lalu coba /lowongan_baru lagi.")
            return

        try:
            started = await trigger_search(user_id, keywords, location)
        except RuntimeError as e:  # 409 antrean dipakai proses lain
            log.warning("cari user %s sibuk: %s", user_id, e)
            await say(_BUSY)
            return
        except Exception as e:
            log.error("gagal cari user %s: %s", user_id, e)
            await say(_ERR)
            return

        await say("🔎 Mencari lowongan baru untukmu. Setiap langkah selesai, saya kabari di chat ini.")
        run_id = started["run_id"]
        application.create_task(
            _run(application.bot, chat_id, user_id, lambda p: _search_flow(p, user_id, run_id))
        )
        launched = True
    finally:
        if not launched:
            _active.pop(user_id, None)

async def cari_job(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return
    location = " ".join(context.args or []).strip()
    await _start_search(
        context.application, update.effective_chat.id, get_user_id(update), location,
        lambda t: reply(update.message, t),
    )

async def on_search_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """jobsrch:go:<token> / jobsrch:no:<token> — konfirmasi pencarian yang diminta lewat chat AI."""
    query = update.callback_query
    await query.answer()
    if not is_allowed_chat(query.message.chat.id):
        return
    _, mode, token = query.data.split(":", 2)
    payload = take_pending(token, get_user_id(update))
    if not payload or payload.get("kind") != "job_search":
        await query.edit_message_text("Tombol sudah kedaluwarsa. Minta cari lowongan lagi.")
        return
    if mode == "no":
        await query.edit_message_text("❌ Pencarian dibatalkan.")
        return
    await query.edit_message_reply_markup(reply_markup=None)
    await _start_search(
        context.application, query.message.chat.id, get_user_id(update), payload.get("location", ""),
        lambda t: reply(query.message, t),
    )

async def scoring_job(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return

    user_id = get_user_id(update)
    if not _claim(user_id, "skor"):
        await reply(update.message, busy_text(user_id))
        return
    context.application.create_task(
        _run(context.bot, update.effective_chat.id, user_id, lambda p: _score_step(p, user_id))
    )

async def on_detail_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_allowed_chat(query.message.chat.id):
        return

    action = query.data.split(":", 1)[1]
    if action == "done":
        await query.edit_message_text(f"{query.message.text}\n\n🏁 Selesai.")
        return

    user_id = get_user_id(update)
    if not _claim(user_id, "detail"):
        await reply(query.message, busy_text(user_id))
        return

    step = _score_step if action == "score" else _detail_loop
    context.application.create_task(
        _run(context.bot, query.message.chat.id, user_id, lambda p: step(p, user_id))
    )
    await query.edit_message_text(f"{query.message.text}\n\n⏳ Melanjutkan...")


async def list_job(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return
    await reply(update.message, f"⏳ Mengambil data... ")
    try:
        jobs = await list_scored_jobs(get_user_id(update))
    except Exception as e:
        log.error("gagal list_job user %s: %s", get_user_id(update), e)
        await reply(update.message, _ERR)
        return
    if not jobs:
        await reply(update.message, "Belum ada lowongan yang sudah dihitung kecocokannya. Jalankan /lowongan_baru dulu.")
        return
    lines = [
        f"{i}. {round(j['score'] * 100)}% | {j.get('title')} - {j.get('company')}\n   {j.get('apply_url') or '-'}"
        for i, j in enumerate(jobs, 1)
    ]
    await reply(update.message, f"📋 Lowongan paling cocok untukmu ({len(jobs)}):\n\n" + "\n\n".join(lines))


def register(app: Application) -> None:
    # nama lama tetap jalan sebagai alias
    app.add_handler(CommandHandler(["lowongan_baru", "cari", "cari_job"], cari_job))
    app.add_handler(CommandHandler(["skor", "scoring_job"], scoring_job))
    app.add_handler(CommandHandler(["lowongan", "list_job"], list_job))
    app.add_handler(CallbackQueryHandler(on_search_button, pattern=r"^jobsrch:"))
    app.add_handler(CallbackQueryHandler(on_detail_button, pattern=r"^jobdet:"))
