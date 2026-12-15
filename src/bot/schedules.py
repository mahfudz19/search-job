import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from bot.auth import get_user_id, require_role
from bot.chat import reply
from db.schedules import delete_schedule, get_schedules, update_schedule

log = logging.getLogger(__name__)


@require_role("admin", "user")
async def jadwal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    items = get_schedules(get_user_id(update))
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


@require_role("admin", "user")
async def on_schedule_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    action, schedule_id = query.data.split(":", 1)
    user_id = get_user_id(update)
    if action == "sdel":
        ok = delete_schedule(schedule_id, user_id)
        note = "🗑 Jadwal dihapus." if ok else "Gagal: jadwal tidak ditemukan."
    else:
        enabled = action == "son"
        ok = update_schedule(schedule_id, user_id, enabled=enabled)
        note = f"Status: {'Aktif' if enabled else 'Pause'}." if ok else "Gagal: jadwal tidak ditemukan."
    await query.edit_message_text(f"{query.message.text}\n\n{note}")


def register(app: Application) -> None:
    app.add_handler(CommandHandler("jadwal", jadwal))
    app.add_handler(CallbackQueryHandler(on_schedule_button, pattern=r"^(son|soff|sdel):"))
