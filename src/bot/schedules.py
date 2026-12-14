import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from bot.auth import is_allowed_chat, require_auth
from bot.chat import reply
from db.store import delete_schedule, get_schedules, update_schedule

log = logging.getLogger(__name__)


async def jadwal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return
    items = get_schedules(update.effective_chat.id)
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
        await reply(update.message, text, reply_markup=kb)


async def on_schedule_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_allowed_chat(query.message.chat.id):
        return

    action, schedule_id = query.data.split(":", 1)
    chat_id = query.message.chat.id
    if action == "sdel":
        ok = delete_schedule(schedule_id, chat_id=chat_id)
        note = "🗑 Jadwal dihapus." if ok else "Gagal: jadwal tidak ditemukan."
    else:
        enabled = action == "son"
        ok = update_schedule(schedule_id, chat_id=chat_id, enabled=enabled)
        note = f"Status: {'Aktif' if enabled else 'Pause'}." if ok else "Gagal: jadwal tidak ditemukan."
    await query.edit_message_text(f"{query.message.text}\n\n{note}")


def register(app: Application) -> None:
    app.add_handler(CommandHandler("jadwal", jadwal))
    app.add_handler(CallbackQueryHandler(on_schedule_button, pattern=r"^(son|soff|sdel):"))
