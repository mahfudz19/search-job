import asyncio
import logging
import os
import traceback
from pathlib import Path

from telegram import Update
from telegram.error import NetworkError
from telegram.ext import Application, ContextTypes

from bot import auth, chat, finance, jobs, profile, schedules
from bot.server import serve_http
from db.users import ensure_admin_telegram_user

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]

LOG_DIR = Path(__file__).resolve().parent.parent.parent / ".logs"
LOG_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_DIR / "bot.log", encoding="utf-8"),
    ],
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger(__name__)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    if isinstance(context.error, NetworkError):
        frames = traceback.extract_tb(context.error.__traceback__)
        app_frames = [f for f in frames if f"{os.sep}src{os.sep}" in f.filename]
        loc = app_frames[-1] if app_frames else (frames[-1] if frames else None)
        where = f"{os.path.basename(loc.filename)}:{loc.lineno} ({loc.name})" if loc else "unknown"
        log.warning("Koneksi ke Telegram gagal [%s]: %r", where, context.error)
        return
    log.error("Error saat memproses update: %s", context.error, exc_info=context.error)
    if isinstance(update, Update) and auth.is_allowed(update) and update.effective_message:
        msg = str(context.error).strip().splitlines()[0][:150]
        try:
            await update.effective_message.reply_text(f"⚠️ {type(context.error).__name__}: {msg}")
        except Exception:
            pass


def main():
    ensure_admin_telegram_user(auth.ALLOWED_CHAT_ID, "", "Admin")
    app = Application.builder().token(TOKEN).connect_timeout(15).read_timeout(15).build()
    chat.register(app)
    auth.register(app)
    jobs.register(app)
    profile.register(app)
    schedules.register(app)
    finance.register(app)
    app.add_error_handler(error_handler)

    webhook_url = os.environ.get("WEBHOOK_URL")
    port = int(os.environ.get("PORT") or 8080)
    if webhook_url or os.environ.get("OAUTH_REDIRECT_URI") or os.environ.get("PORT"):
        asyncio.run(serve_http(app, TOKEN, port, webhook_url))
    else:
        log.info("bot mulai polling")
        app.run_polling()


if __name__ == "__main__":
    main()
