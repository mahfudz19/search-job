import asyncio
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import NetworkError
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

from agent import run_agent
from db.users import get_google_scopes
from tools.email import discard_draft, send_draft
from utils.files import to_content

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 10 * 1024 * 1024 # 10 MB

_GOOGLE_INTENT_RE = re.compile(
    r"\b(cek|baca|lihat|buka|hapus|kirim|cari|jadwal|agenda)\b.*\b(email|gmail|inbox|kalender|calendar|agenda)\b"
    r"|\b(email|gmail|inbox|kalender|calendar)\s+(saya|ku|gw|aku)\b",
    re.IGNORECASE,
)


async def reply(message, text: str, **kwargs):
    for attempt in range(3):
        try:
            return await message.reply_text(text, **kwargs)
        except NetworkError:
            if attempt == 2:
                raise
            await asyncio.sleep(0.5 * (attempt + 1))


async def _to_agent_input(msg) -> tuple[str | list, str | None]:
    """Return (input untuk AI, label untuk history). Isi file tidak disimpan ke history."""
    att = msg.photo[-1] if msg.photo else (msg.document or msg.voice or msg.audio)
    if att is None:
        return msg.text, None
    name = getattr(att, "file_name", None) or ("foto.jpg" if msg.photo else "voice.ogg")
    mime = getattr(att, "mime_type", None) or ("image/jpeg" if msg.photo else "audio/ogg")
    if att.file_size and att.file_size > MAX_FILE_BYTES:
        raise ValueError(f"file {name} lebih dari 10 MB")
    data = bytes(await (await att.get_file()).download_as_bytearray())
    caption = msg.caption or ""
    return await to_content(data, name, mime, caption), f"[lampiran: {name}] {caption}".strip()

async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from bot.auth import get_user_id, get_user_role, handle_registration_input, login_preset_keyboard, require_auth
    from bot.profile import handle_profile_input

    if await handle_registration_input(update, context):
        return
    if await handle_profile_input(update, context):
        return
    if not await require_auth(update):
        return
    user_id = get_user_id(update)
    if not get_google_scopes(user_id) and _GOOGLE_INTENT_RE.search(update.message.text or update.message.caption or ""):
        await reply(
            update.message,
            "Akun Google kamu belum terhubung. Pilih tingkat akses di bawah untuk login:",
            reply_markup=login_preset_keyboard(),
        )
        return
    role = get_user_role(update.effective_user.id)
    user_input, history_text = await _to_agent_input(update.message)
    text_reply, pending_actions = await run_agent(
        user_id, user_input, role=role, chat_id=update.effective_chat.id, history_text=history_text,
    )
    await reply(update.message, text_reply or "Maaf, tidak ada respons.")
    for item in pending_actions:
        buttons = item.get("buttons") or [
            ("✅ Setuju", f"ok:{item['job_id']}"),
            ("❌ Tolak", f"no:{item['job_id']}"),
        ]
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in buttons]])
        await reply(update.message, item["label"], reply_markup=keyboard)


async def on_draft_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from bot.auth import get_user_id, is_allowed_chat

    query = update.callback_query
    await query.answer()
    if not is_allowed_chat(query.message.chat.id):
        return

    action, draft_id = query.data.split(":", 1)
    user_id = get_user_id(update)
    try:
        if action == "send":
            await asyncio.to_thread(send_draft, draft_id, user_id)
            note = "✅ Email terkirim."
        else:
            await asyncio.to_thread(discard_draft, draft_id, user_id)
            note = "🗑 Draft dibatalkan."
    except Exception as e:
        log.error("gagal %s draft %s: %s", action, draft_id, e)
        note = f"Gagal: {e}"
    await query.edit_message_text(f"{query.message.text}\n\n{note}")


def register(app: Application) -> None:
    media = filters.PHOTO | filters.VOICE | filters.AUDIO | filters.Document.ALL
    app.add_handler(MessageHandler((filters.TEXT | media) & ~filters.COMMAND, on_message))
    app.add_handler(CallbackQueryHandler(on_draft_button, pattern=r"^(send|drop):"))
