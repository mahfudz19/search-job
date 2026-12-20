import asyncio
import logging
import random
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from bot.auth import get_user_id, is_allowed_chat, require_auth
from bot.chat import reply
from db.job import bulk_upsert_jobs, count_pending_details, pending_detail_ids, update_job_detail
from db.user_jobs import bulk_upsert_user_jobs, list_user_jobs, update_user_job_status
from get_job.dedupe_jobs import run_dedupe_linkedin
from get_job.fetch_detail.job_linkedin import fetch_linkedin_detail

log = logging.getLogger(__name__)
_LINKEDIN_LOCK = asyncio.Lock()
_BATCH_SIZE = 10
_START_GAP = (10.0, 18.0)  # jeda awal: Stage 1 baru saja menembak LinkedIn

def _apply_text(j: dict) -> str:
    """Teks cara melamar dari field apply_* di dokumen jobs."""
    m = j.get("apply_method", "unknown")
    if m == "email":
        return "📧 Kirim lamaran ke: " + ", ".join(j.get("apply_emails", []))
    if m == "external_url":
        return "🔗 Daftar via: " + (j.get("apply_urls") or [j.get("apply_url", "")])[0]
    if m == "easy_apply":
        return f"⚡ Easy Apply (login LinkedIn): {j.get('apply_url', '')}"
    if m == "external":
        if j.get("external_apply_url"):
            return f"🌐 Situs perusahaan: {j['external_apply_url']}"
        return f"🌐 Lamar di situs perusahaan (buka LinkedIn untuk link): {j.get('apply_url', '')}"
    return f"❓ Cara daftar tidak terdeteksi, buka: {j.get('apply_url', '')}"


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
    buttons.append(InlineKeyboardButton("🏁 Selesai", callback_data="jobdet:done"))
    await bot.send_message(chat_id=chat_id, text=text, reply_markup=InlineKeyboardMarkup([buttons]))


async def lowongan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return
    jobs = await asyncio.to_thread(list_user_jobs, get_user_id(update), "new", None, 5)
    if not jobs:
        await reply(update.message, "Belum ada lowongan baru. Jalankan /cari_job dulu.")
        return
    for j in jobs:
        if j.get("detail_status") == "done":
            how = _apply_text(j)
        elif j.get("detail_status") == "pending":
            how = "⏳ Detail belum diambil, cara daftar belum diketahui."
        else:
            how = f"❓ Detail gagal diambil, buka: {j.get('apply_url', '')}"
        text = f"{j.get('title')} - {j.get('company')}\n📍 {j.get('location', '-')}\n{how}"
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Setuju", callback_data=f"ok:{j['id']}"),
            InlineKeyboardButton("❌ Tolak", callback_data=f"no:{j['id']}"),
        ]])
        await reply(update.message, text, reply_markup=kb, disable_web_page_preview=True)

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
        await reply(update.message, msg + "\nSemua detail sudah tersedia.")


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
    app.add_handler(CommandHandler("lowongan", lowongan))
    app.add_handler(CallbackQueryHandler(on_detail_button, pattern=r"^jobdet:"))
    app.add_handler(CallbackQueryHandler(on_job_button, pattern=r"^(ok|no):"))