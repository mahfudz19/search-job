import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from bot.auth import is_allowed_chat, require_auth
from bot.chat import reply
from db.store import get_jobs, set_job_status

log = logging.getLogger(__name__)


async def lowongan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return
    jobs = get_jobs(status="new", limit=5)
    if not jobs:
        await update.message.reply_text("Tidak ada lowongan baru.")
        return
    for j in jobs:
        text = f"{j.get('score', 0):.2f} | {j.get('title')} - {j.get('company')}"
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Setuju", callback_data=f"ok:{j['id']}"),
            InlineKeyboardButton("❌ Tolak", callback_data=f"no:{j['id']}"),
        ]])
        await reply(update.message, text, reply_markup=keyboard)


async def on_job_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_allowed_chat(query.message.chat.id):
        return

    action, job_id = query.data.split(":", 1)
    status = {"ok": "approved", "no": "rejected"}[action]

    if set_job_status(job_id, status):
        log.info("job %s -> %s oleh chat %s", job_id, status, query.message.chat.id)
        await query.edit_message_text(f"{query.message.text}\n\nStatus: {status}")
    else:
        log.error("job %s tidak ditemukan saat set status %s", job_id, status)
        await query.edit_message_text(f"{query.message.text}\n\nGagal: lowongan tidak ditemukan.")


def register(app: Application) -> None:
    app.add_handler(CommandHandler("lowongan", lowongan))
    app.add_handler(CallbackQueryHandler(on_job_button, pattern=r"^(ok|no):"))
