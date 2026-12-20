import asyncio
import logging
import random
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from bot.auth import get_user_id, is_allowed_chat, require_auth
from bot.chat import reply
from db.job import bulk_upsert_jobs, count_pending_details, pending_detail_ids, update_job_detail
from db.user_jobs import bulk_upsert_user_jobs, pending_score_job_ids, update_user_job_status
from get_job.dedupe_jobs import run_dedupe_linkedin
from get_job.fetch_detail.job_linkedin import fetch_linkedin_detail

log = logging.getLogger(__name__)
_LINKEDIN_LOCK = asyncio.Lock()
_BATCH_SIZE = 10
_START_GAP = (10.0, 18.0)

def _fetch_detail_batch(limit: int = _BATCH_SIZE) -> tuple[int, int, bool]:
    """Fetch detail pending secara serial, simpan per item. Return (done, failed, stopped)."""
    ids = pending_detail_ids(limit=limit)
    done = failed = 0
    stopped = False

    for i, jid in enumerate(ids):
        if i == 0:
            time.sleep(random.uniform(*_START_GAP))
        try:
            detail = fetch_linkedin_detail(jid)
        except Exception as e:
            log.warning("error parse detail %s: %s", jid, e)
            update_job_detail(jid, {"detail_status": "error"})
            failed += 1
            continue

        if detail is None:  # 429 / 999 / timeout berulang: berhenti, sisanya tetap pending
            stopped = True
            break

        update_job_detail(jid, detail)  # simpan per item, progres aman jika proses putus
        if detail.get("detail_status") == "done":
            done += 1
        else:
            failed += 1

    return done, failed, stopped


async def _run_detail_bg(bot, chat_id: int) -> None:
    if _LINKEDIN_LOCK.locked():
        await bot.send_message(chat_id=chat_id, text="⏳ Antrean LinkedIn sedang berjalan, tunggu sebentar.")
        return

    try:
        async with _LINKEDIN_LOCK:
            done, failed, stopped = await asyncio.to_thread(_fetch_detail_batch)
        remaining = await asyncio.to_thread(count_pending_details)
    except Exception as e:
        log.exception("gagal batch detail: %s", e)
        await bot.send_message(chat_id=chat_id, text=f"⚠️ Batch detail gagal: {e}")
        return

    if done == 0 and failed == 0 and not stopped:
        return  # tidak ada yang pending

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
    if _LINKEDIN_LOCK.locked():
        await reply(update.message, "⏳ Pencarian LinkedIn sedang berjalan. Coba sebentar lagi.")
        return

    user_id = get_user_id(update)
    location = " ".join(context.args or []).strip()

    await reply(update.message, "⏳ Mencari lowongan LinkedIn...")
    try:
        async with _LINKEDIN_LOCK:
            saved, added, skipped_dup, skipped_old = await asyncio.to_thread(
                run_dedupe_linkedin, user_id=user_id, location=location,
            )
        job_list = list(saved.values())
        g_res = await asyncio.to_thread(bulk_upsert_jobs, job_list)
        u_res = await asyncio.to_thread(bulk_upsert_user_jobs, user_id, job_list)
        pending = await asyncio.to_thread(count_pending_details)
    except ValueError as e:
        await reply(update.message, f"⚠️ {e} Kirim CV/PDF dulu agar keyword terisi.")
        return
    except Exception as e:
        log.error("gagal cari_job user %s: %s", user_id, e)
        await reply(update.message, f"Gagal mencari lowongan: {e}")
        return

    msg = (
        f"✅ Stage 1 selesai! Baru untukmu: {u_res['upserted']} "
        f"(baru di DB global: {g_res['upserted']} | duplikat: {skipped_dup} | lama: {skipped_old})"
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
    if _LINKEDIN_LOCK.locked():
        await reply(update.message, "⏳ Pengambilan detail lowongan masih berjalan. Tunggu sampai selesai sebelum /scoring_job.")
        return

    user_id = get_user_id(update)
    pending = await asyncio.to_thread(count_pending_details)
    if pending > 0:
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

    ready_ids = await asyncio.to_thread(pending_score_job_ids, user_id)
    if not ready_ids:
        await reply(update.message, "✅ Semua detail sudah selesai dan tidak ada lowongan baru yang perlu di-score.")
        return

    await reply(update.message, f"⏳ Menghitung skor kecocokan untuk {len(ready_ids)} lowongan...")
    try:
        from get_job.match_jobs import score_user_jobs

        scored = await asyncio.to_thread(score_user_jobs, user_id, ready_ids)
    except ModuleNotFoundError:
        await reply(update.message, "⚠️ Library ML (sentence-transformers) belum terpasang di environment ini.")
        return
    except ValueError as e:
        await reply(update.message, f"⚠️ {e}")
        return
    except Exception as e:
        log.error("gagal scoring_job user %s: %s", user_id, e)
        await reply(update.message, f"Gagal menghitung skor: {e}")
        return

    top = "\n".join(f"• {j['score']:.2f} | {j.get('title')} - {j.get('company')}" for j in scored[:5])
    await reply(
        update.message,
        f"✅ Scoring selesai ({len(scored)} lowongan).\n\nTop cocok:\n{top}\n\nKetik /lowongan untuk melihat detail & cara melamar.",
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


async def on_job_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_allowed_chat(query.message.chat.id):
        return

    action, job_id = query.data.split(":", 1)
    status = {"ok": "approved", "no": "rejected"}[action]
    if update_user_job_status(get_user_id(update), job_id, status):
        await query.edit_message_text(f"{query.message.text}\n\nStatus: {status}")


def register(app: Application) -> None:
    app.add_handler(CommandHandler("cari_job", cari_job))
    app.add_handler(CommandHandler("scoring_job", scoring_job))
    app.add_handler(CallbackQueryHandler(on_detail_button, pattern=r"^jobdet:"))
    app.add_handler(CallbackQueryHandler(on_job_button, pattern=r"^(ok|no):"))