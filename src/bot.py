import asyncio
import json
import logging
import os
import re
import traceback

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import NetworkError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from pathlib import Path

from agent import run_agent
from db.store import delete_schedule, get_jobs, get_schedules, set_job_status, update_schedule
from tools.email import discard_draft, send_draft

load_dotenv()

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ALLOWED_CHAT_ID = int(os.environ["ALLOWED_CHAT_ID"])

LOG_DIR = Path(__file__).resolve().parent.parent / ".logs"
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
log = logging.getLogger("bot")


def is_allowed(update: Update) -> bool:
    if update.effective_chat is None:
        return False
    if update.effective_chat.id != ALLOWED_CHAT_ID:
        log.warning("akses ditolak untuk chat %s", update.effective_chat.id)
        return False
    return True


_HELP_TEXT = (
    "Bot aktif. Perintah yang tersedia (0 token):\n"
    "• /lowongan — lihat 5 lowongan baru\n"
    "• /jadwal — lihat, pause, atau hapus jadwal otomatis\n"
    "• /help — tampilkan daftar perintah ini\n\n"
    "Atau kirim chat biasa untuk:\n"
    "• Cek / tambah / hapus agenda Google Calendar\n"
    "• Cek / baca / buat draft email Gmail\n"
    "• Buat / ubah jadwal otomatis harian\n"
    "• Ubah persona atau memori bot"
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        await update.message.reply_text("Maaf, bot ini privat.")
        return
    await _reply(update.message, _HELP_TEXT)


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


async def jadwal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    items = get_schedules(ALLOWED_CHAT_ID)
    if not items:
        await update.message.reply_text("Belum ada jadwal.")
        return
    for s in items:
        enabled = s.get("enabled", True)
        days = ",".join(s["days"]) if s.get("days") else "tiap hari"
        status = "Aktif" if enabled else "Pause"
        text = f"⏰ {s['time']} WIB ({days}) · {status}\n{s['prompt']}"
        toggle_btn = InlineKeyboardButton(
            "⏸ Pause" if enabled else "▶️ Aktifkan",
            callback_data=f"{'soff' if enabled else 'son'}:{s['id']}",
        )
        kb = InlineKeyboardMarkup([[toggle_btn, InlineKeyboardButton("🗑 Hapus", callback_data=f"sdel:{s['id']}")]])
        await _reply(update.message, text, reply_markup=kb)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.message.chat.id != ALLOWED_CHAT_ID:
        log.warning("tombol ditekan dari chat tidak dikenal %s", query.message.chat.id)
        return

    action, job_id = query.data.split(":", 1)
    if action in ("son", "soff", "sdel"):
        if action == "sdel":
            ok = delete_schedule(job_id, chat_id=ALLOWED_CHAT_ID)
            note = "🗑 Jadwal dihapus." if ok else "Gagal: jadwal tidak ditemukan."
        else:
            enabled = action == "son"
            ok = update_schedule(job_id, chat_id=ALLOWED_CHAT_ID, enabled=enabled)
            note = f"Status: {'Aktif' if enabled else 'Pause'}." if ok else "Gagal: jadwal tidak ditemukan."
        await query.edit_message_text(f"{query.message.text}\n\n{note}")
        return

    if action in ("send", "drop"):
        try:
            if action == "send":
                await asyncio.to_thread(send_draft, job_id)
                note = "✅ Email terkirim."
            else:
                await asyncio.to_thread(discard_draft, job_id)
                note = "🗑 Draft dibatalkan."
        except Exception as e:
            log.error("gagal %s draft %s: %s", action, job_id, e)
            note = f"Gagal: {e}"
        await query.edit_message_text(f"{query.message.text}\n\n{note}")
        return

    status = {"ok": "approved", "no": "rejected"}[action]

    if set_job_status(job_id, status):
        log.info("job %s -> %s oleh chat %s", job_id, status, query.message.chat.id)
        await query.edit_message_text(f"{query.message.text}\n\nStatus: {status}")
    else:
        log.error("job %s tidak ditemukan saat set status %s", job_id, status)
        await query.edit_message_text(f"{query.message.text}\n\nGagal: lowongan tidak ditemukan.")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    if isinstance(context.error, NetworkError):
        frames = traceback.extract_tb(context.error.__traceback__)
        app_frames = [f for f in frames if f"{os.sep}src{os.sep}" in f.filename]
        loc = app_frames[-1] if app_frames else (frames[-1] if frames else None)
        where = f"{os.path.basename(loc.filename)}:{loc.lineno} ({loc.name})" if loc else "unknown"
        log.warning("Koneksi ke Telegram gagal [%s]: %r", where, context.error)
        return
    log.error("Error saat memproses update: %s", context.error, exc_info=context.error)
    if (
        isinstance(update, Update)
        and update.effective_chat
        and update.effective_chat.id == ALLOWED_CHAT_ID
        and update.effective_message
    ):
        msg = str(context.error).strip().splitlines()[0][:150]
        try:
            await update.effective_message.reply_text(f"⚠️ {type(context.error).__name__}: {msg}")
        except Exception:
            pass


async def _reply(message, text: str, **kwargs):
    for attempt in range(3):
        try:
            return await message.reply_text(text, **kwargs)
        except NetworkError:
            if attempt == 2:
                raise
            await asyncio.sleep(0.5 * (attempt + 1))


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    reply, pending_actions = await run_agent(update.effective_chat.id, update.message.text)
    await _reply(update.message, reply or "Maaf, tidak ada respons.")
    for item in pending_actions:
        buttons = item.get("buttons") or [
            ("✅ Setuju", f"ok:{item['job_id']}"),
            ("❌ Tolak", f"no:{item['job_id']}"),
        ]
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in buttons]])
        await _reply(update.message, item["label"], reply_markup=keyboard)

async def _serve_webhook(app: Application, listen_port: int, webhook_url: str | None):
    import tornado.web
    from tick import run_due_schedules

    tick_secret = os.environ.get("TICK_SECRET", "")

    class WebhookHandler(tornado.web.RequestHandler):
        async def post(self):
            data = json.loads(self.request.body)
            await app.update_queue.put(Update.de_json(data, app.bot))
            self.write("ok")

    class TickHandler(tornado.web.RequestHandler):
        async def post(self):
            if not tick_secret or self.request.headers.get("X-Tick-Secret") != tick_secret:
                self.set_status(403)
                self.write("forbidden")
                return
            ran = await run_due_schedules(bot=app.bot)
            self.write(json.dumps({"ok": True, "ran": ran}))

    server = tornado.web.Application([
        (rf"/{re.escape(TOKEN)}", WebhookHandler),
        (r"/tick", TickHandler),
    ])
    async with app:
        await app.start()
        if webhook_url:
            await app.bot.set_webhook(f"{webhook_url.rstrip('/')}/{TOKEN}")
        server.listen(listen_port, address="0.0.0.0")
        log.info("bot mulai webhook di port %s", listen_port)
        await asyncio.Event().wait()


def main():
    app = Application.builder().token(TOKEN).connect_timeout(15).read_timeout(15).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler("lowongan", lowongan))
    app.add_handler(CommandHandler("jadwal", jadwal))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(error_handler)

    webhook_url = os.environ.get("WEBHOOK_URL")
    port = os.environ.get("PORT")
    if webhook_url or port:
        asyncio.run(_serve_webhook(app, int(port or 8080), webhook_url))
    else:
        log.info("bot mulai polling")
        app.run_polling()
    


if __name__ == "__main__":
    main()