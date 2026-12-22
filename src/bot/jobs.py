import asyncio
import logging
import random
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, ExtBot

from bot.auth import get_user_id, is_allowed_chat, require_auth
from bot.chat import reply
from db.profile import get_profile
from get_job.scraping_client import trigger_search, wait_run
from get_job.scraping_detail_client import trigger_details
from get_job.scoring_client import score_jobs, PendingDetailsError


log = logging.getLogger(__name__)
_LINKEDIN_LOCK = asyncio.Lock()
_BATCH_SIZE = 10
_START_GAP = (10.0, 18.0)


async def _run_detail_bg(bot: ExtBot[None], chat_id: int, user_id: str = "system") -> None:
    try:
        started = await trigger_details(user_id=user_id, limit=_BATCH_SIZE)
        run = await wait_run(started["run_id"], timeout=300.0)
    except RuntimeError as e:  # 409 antrean sedang berjalan
        await bot.send_message(chat_id=chat_id, text=f"⏳ {e}")
        return
    except Exception as e:
        log.exception("gagal batch detail: %s", e)
        await bot.send_message(chat_id=chat_id, text=f"⚠️ Batch detail gagal: {e}")
        return

    if run.get("status") == "failed":
        await bot.send_message(chat_id=chat_id, text=f"⚠️ Batch detail gagal: {run.get('error') or 'unknown error'}")
        return

    r = run.get("result") or {}
    done = r.get("done", 0)
    failed = r.get("failed", 0)
    stopped = r.get("stopped", False) or run.get("status") == "partial"
    remaining = r.get("remaining_pending", 0)

    if done == 0 and failed == 0 and not stopped:
        return

    status = "⏸ Berhenti sementara (rate limit)" if stopped else "✅ Batch detail selesai"
    text = f"{status}\nBerhasil: {done} | Gagal: {failed} | Sisa pending: {remaining}"

    buttons = []
    if remaining > 0:
        buttons.append(InlineKeyboardButton(f"▶️ Lanjut ({min(remaining, _BATCH_SIZE)})", callback_data="jobdet:next"))
    else:
        text += "\n\nSemua detail selesai diambil! Jalankan /scoring_job untuk menghitung skor kecocokan."
    buttons.append(InlineKeyboardButton("🏁 Selesai", callback_data="jobdet:done"))
    await bot.send_message(chat_id=chat_id, text=text, reply_markup=InlineKeyboardMarkup([buttons]))


async def cari_job(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return

    user_id = get_user_id(update)
    profile = await asyncio.to_thread(get_profile, user_id)
    keywords = (profile or {}).get("search_keywords") or []
    if not keywords:
        await reply(update.message, "⚠️ Keyword pencarian belum ada. Kirim CV/PDF dulu agar keyword terisi.")
        return

    location = " ".join(context.args or []).strip()
    await reply(update.message, "⏳ Mencari lowongan LinkedIn...")

    try:
        started = await trigger_search(user_id, keywords, location)
        run = await wait_run(started["run_id"])
    except RuntimeError as e:  # 409 antrean sedang berjalan
        await reply(update.message, f"⏳ {e}")
        return
    except Exception as e:
        log.error("gagal cari_job user %s: %s", user_id, e)
        await reply(update.message, f"Gagal mencari lowongan: {e}")
        return

    if run.get("status") == "failed":
        await reply(update.message, f"Gagal mencari lowongan: {run.get('error') or 'unknown error'}")
        return

    r = run.get("result") or {}
    pending = r.get("pending_details", 0)
    msg = (
        f"✅ Stage 1 selesai! Baru untukmu: {r.get('upserted_user', 0)} "
        f"(baru di DB global: {r.get('upserted_global', 0)} | "
        f"duplikat: {r.get('skipped_dup', 0)} | lama: {r.get('skipped_old', 0)})"
    )
    if pending:
        msg += f"\n⏳ Mengambil detail {min(pending, _BATCH_SIZE)}/{pending} lowongan di belakang layar..."
        await reply(update.message, msg)
        context.application.create_task(_run_detail_bg(context.bot, update.effective_chat.id))
    else:
        await reply(update.message, msg + "\nSemua detail sudah tersedia. Jalankan /scoring_job untuk menghitung skor kecocokan.")


async def scoring_job(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return

    user_id = get_user_id(update)
    profile = await asyncio.to_thread(get_profile, user_id)
    if not profile:
        await reply(update.message, "⚠️ Profil belum ada. Kirim CV/PDF dulu sebelum /scoring_job.")
        return

    await reply(update.message, "⏳ Menghitung skor kecocokan lowongan...")
    try:
        res = await score_jobs(user_id, profile)
    except PendingDetailsError as e:
        pending = e.remaining_pending
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton(f"▶️ Lanjut Detail ({min(pending, _BATCH_SIZE)})", callback_data="jobdet:next"),
        ]])
        await reply(
            update.message,
            f"⚠️ Belum semua lowongan selesai diambil detailnya (sisa pending: {pending}).\n"
            "Selesaikan pengambilan detail dulu sebelum menjalankan /scoring_job:",
            reply_markup=kb,
        )
        return
    except RuntimeError as e:  # 409 detail masih berjalan
        await reply(update.message, f"⏳ {e}. Tunggu sampai selesai sebelum /scoring_job.")
        return
    except ValueError as e:  # 400 profil kurang lengkap / 503 ML belum terpasang
        await reply(update.message, f"⚠️ {e}")
        return
    except Exception as e:
        log.error("gagal scoring_job user %s: %s", user_id, e)
        await reply(update.message, f"Gagal menghitung skor: {e}")
        return

    count = res.get("count", 0)
    if count == 0:
        await reply(update.message, "✅ Semua detail sudah selesai dan tidak ada lowongan baru yang perlu di-score.")
        return

    top = "\n".join(
        f"• {j['score']:.2f} | {j.get('title')} - {j.get('company')}"
        for j in (res.get("top") or [])[:5]
    )
    await reply(
        update.message,
        f"✅ Scoring selesai ({count} lowongan).\n\nTop cocok:\n{top}\n\nKetik /lowongan untuk melihat detail & cara melamar.",
    )


async def on_detail_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_allowed_chat(query.message.chat.id):
        return

    action = query.data.split(":", 1)[1]
    if action == "done":
        await query.edit_message_text(f"{query.message.text}\n\n🏁 Ditutup.")
        return

    await query.edit_message_text(f"{query.message.text}\n\n⏳ Melanjutkan batch berikutnya...")
    context.application.create_task(_run_detail_bg(context.bot, query.message.chat.id))


def register(app: Application) -> None:
    app.add_handler(CommandHandler("cari_job", cari_job))
    app.add_handler(CommandHandler("scoring_job", scoring_job))
    app.add_handler(CallbackQueryHandler(on_detail_button, pattern=r"^jobdet:"))