import logging
import os

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import NetworkError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from db.store import get_jobs, set_job_status

load_dotenv()

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ALLOWED_CHAT_ID = int(os.environ["ALLOWED_CHAT_ID"])

os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(".logs/bot.log", encoding="utf-8"),
    ],
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")


def is_allowed(update: Update) -> bool:
    if update.effective_chat is None:
        return False
    if update.effective_chat.id != ALLOWED_CHAT_ID:
        log.warning("akses ditolak untuk chat %s", update.effective_chat.id)
        return False
    return True


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        await update.message.reply_text("Maaf, bot ini privat.")
        return
    await update.message.reply_text("Bot aktif. Coba /lowongan")


async def lowongan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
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
        await update.message.reply_text(text, reply_markup=keyboard)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.message.chat.id != ALLOWED_CHAT_ID:
        log.warning("tombol ditekan dari chat tidak dikenal %s", query.message.chat.id)
        return

    action, job_id = query.data.split(":", 1)
    status = {"ok": "approved", "no": "rejected"}[action]

    if set_job_status(job_id, status):
        log.info("job %s -> %s oleh chat %s", job_id, status, query.message.chat.id)
        await query.edit_message_text(f"{query.message.text}\n\nStatus: {status}")
    else:
        log.error("job %s tidak ditemukan saat set status %s", job_id, status)
        await query.edit_message_text(f"{query.message.text}\n\nGagal: lowongan tidak ditemukan.")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    if isinstance(context.error, NetworkError):
        log.warning("Koneksi ke Telegram gagal: %s", context.error)
        return
    log.error("Error saat memproses update: %s", context.error, exc_info=context.error)


def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("lowongan", lowongan))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(error_handler)
    log.info("bot mulai polling")
    app.run_polling()


if __name__ == "__main__":
    main()