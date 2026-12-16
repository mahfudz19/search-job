import asyncio
import hashlib
import logging
import re
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import NetworkError
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

from agent import run_agent
from db.users import get_google_scopes
from tools.email import discard_draft, send_draft
from utils.files import ext_of, is_image, to_content
from utils.google_oauth import SERVICE_LABELS, has_access

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 10 * 1024 * 1024 # 10 MB

_WORKSPACE_RE = {
    "sheets": re.compile(r"\b(spreadsheets?|g?sheets?)\b", re.IGNORECASE),
    "docs": re.compile(r"\b(google\s+docs?|gdocs?|docs)\b", re.IGNORECASE),
    "slides": re.compile(r"\b(slides?|presentasi|powerpoint|ppt)\b", re.IGNORECASE),
    "drive": re.compile(r"\b(google\s+drive|gdrive|drive)\b", re.IGNORECASE),
}
_WRITE_RE = re.compile(
    r"\b(buat|bikin|tambah|ubah|edit|hapus|isikan|ekspor|export|update|rename|pindah|bagikan|share)\b", re.IGNORECASE
)

def _workspace_need(text: str) -> tuple[str, bool] | None:
    """Layanan Google Workspace yang disebut user + apakah butuh izin tulis; None jika tidak disebut."""
    for service, pattern in _WORKSPACE_RE.items():
        if pattern.search(text):
            return service, bool(_WRITE_RE.search(text))
    return None

_GOOGLE_INTENT_RE = re.compile(
    r"\b(cek|baca|lihat|buka|hapus|kirim|cari|jadwal|agenda)\b.*\b(email|gmail|inbox|kalender|calendar|agenda)\b"
    r"|\b(email|gmail|inbox|kalender|calendar)\s+(saya|ku|gw|aku)\b",
    re.IGNORECASE,
)
_FINANCE_INTENT_RE = re.compile(
    r"\b(pengeluaran|pemasukan|keuangan|omset|saldo|struk|nota|jajan)\b"
    r"|\b(catat|beli|bayar|dapat|terima)\b.*(\brp\s?\d|\d+\s?(rb|ribu|k|jt|juta)\b|\d{4,})",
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
    att = _attachment(msg)
    if att is None:
        return msg.text, None
    return await _file_input(att, msg.caption or "")


def _attachment(msg):
    # foto: ukuran kedua terbesar (~800px) cukup untuk struk dan jauh lebih murah dibanding ukuran penuh
    if msg.photo:
        return msg.photo[-2] if len(msg.photo) > 1 else msg.photo[-1]
    return msg.document or msg.voice or msg.audio


def _file_meta(att) -> tuple[str, str]:
    is_photo = hasattr(att, "width") and not hasattr(att, "file_name")
    name = getattr(att, "file_name", None) or ("foto.jpg" if is_photo else "voice.ogg")
    mime = getattr(att, "mime_type", None) or ("image/jpeg" if is_photo else "audio/ogg")
    return name, mime


async def _download(att) -> bytes:
    name, _ = _file_meta(att)
    if att.file_size and att.file_size > MAX_FILE_BYTES:
        raise ValueError(f"file {name} lebih dari 10 MB")
    return bytes(await (await att.get_file()).download_as_bytearray())


async def _file_input(att, caption: str) -> tuple[str | list, str]:
    name, mime = _file_meta(att)
    data = await _download(att)
    return await to_content(data, name, mime, caption), f"[lampiran: {name}] {caption}".strip()


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from bot.auth import get_user_id, get_user_role, handle_registration_input, login_preset_keyboard, require_auth
    from bot.finance import handle_finance_input, onboarding_keyboard
    from bot.profile import handle_profile_input
    from db.finance_settings import get_settings

    if await handle_registration_input(update, context):
        return
    if await handle_profile_input(update, context):
        return
    if await handle_finance_input(update, context):
        return
    if not await require_auth(update):
        return
    user_id = get_user_id(update)
    msg_text = update.message.text or update.message.caption or ""
    scopes = get_google_scopes(user_id)
    need = _workspace_need(msg_text)
    if not scopes and (need or _GOOGLE_INTENT_RE.search(msg_text)):
        await reply(
            update.message,
            "Akun Google kamu belum terhubung. Pilih tingkat akses di bawah untuk login:",
            reply_markup=login_preset_keyboard(),
        )
        return
    if need and not has_access(scopes, *need):
        service, write = need
        await reply(
            update.message,
            f"Izin Google {SERVICE_LABELS[service]} belum diberikan (akun kamu login sebelum fitur ini ada). Login ulang dulu:",
            reply_markup=login_preset_keyboard(full_only=write),
        )
        return
    role = get_user_role(update.effective_user.id)
    if await _ask_file_intent(update, context):
        return
    user_input, history_text = await _to_agent_input(update.message)
    if update.message.voice or update.message.audio:
        msg_text = user_input if isinstance(user_input, str) else msg_text  # transkrip voice = perintah
    if get_settings(user_id) is None and _FINANCE_INTENT_RE.search(msg_text):
        context.user_data["fin_pending_text"] = (user_input, time.time())
        await reply(
            update.message,
            "Kamu belum mengatur buku kas & kategori keuangan. Mau pakai pengaturan standar (1 buku Pribadi + kategori umum) atau atur dulu?",
            reply_markup=onboarding_keyboard(),
        )
        return
    text_reply, pending_actions = await run_agent(
        user_id, user_input, role=role, chat_id=update.effective_chat.id, history_text=history_text,
    )
    await _send_result(update.message, text_reply, pending_actions)


async def _send_result(message, text_reply: str | None, pending_actions: list[dict]):
    await reply(message, text_reply or "Maaf, tidak ada respons.")
    for item in pending_actions:
        if item.get("document"):
            await message.reply_document(document=item["document"], filename=item["filename"], caption=item.get("caption"))
            continue
        buttons = item.get("buttons") or [
            ("✅ Setuju", f"ok:{item['job_id']}"),
            ("❌ Tolak", f"no:{item['job_id']}"),
        ]
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in buttons]])
        await reply(message, item["label"], reply_markup=keyboard)


# aksi per jenis file: kode -> (label tombol, instruksi tetap ke AI). Instruksi ringkas = hemat token.
_PHOTO_ACTIONS = {
    "rcpt": ("🧾 Catat sebagai struk",
             "Ini foto struk/nota. Ekstrak transaksinya lalu catat dengan tool finance action=record dalam 1 panggilan, "
             'source=photo, external_id="{ext}". Jika tidak terbaca jelas, tanya user. Balas ringkas.'),
    "desc": ("🔍 Jelaskan gambar", "Jelaskan isi gambar ini secara singkat."),
}
_CV_ACTIONS = {
    "cv": ("📄 Jadikan CV/profil", "Ini CV saya. Ekstrak dan simpan sebagai profil karier."),
    "sum": ("📝 Ringkas isi", "Ringkas isi file ini secara singkat."),
}
_DOC_ACTIONS = {"sum": _CV_ACTIONS["sum"]}
_FILE_TTL = 30 * 60
_CV_EXT = {"pdf", "docx"}
_TEXT_EXT = _CV_EXT | {"xlsx", "csv", "txt", "md"}


def _file_actions(att) -> dict:
    name, mime = _file_meta(att)
    if is_image(name, mime):
        return _PHOTO_ACTIONS
    return _CV_ACTIONS if ext_of(name) in _CV_EXT else _DOC_ACTIONS


async def _ask_file_intent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """File (foto/dokumen) tanpa caption: tanya mau diapakan lewat tombol (0 token), jangan langsung kirim ke AI."""
    msg = update.message
    if msg.caption or msg.voice or msg.audio or not (msg.photo or msg.document):
        return False
    att = _attachment(msg)
    name, mime = _file_meta(att)
    if not is_image(name, mime) and ext_of(name) not in _TEXT_EXT:
        await reply(msg, f"Format .{ext_of(name) or '?'} belum didukung. Kirim foto, PDF, DOCX, XLSX, CSV, atau TXT.")
        return True
    now = time.time()
    store: dict = context.user_data.setdefault("files", {})
    for k in [k for k, v in store.items() if now - v["ts"] > _FILE_TTL]:
        del store[k]

    group = msg.media_group_id
    token = next((k for k, v in store.items() if group and v["group"] == group), None)
    if token:  # foto berikutnya dari album yang sama: gabung, tidak tanya ulang
        store[token]["atts"].append(att)
        return True
    token = f"{msg.message_id}"
    store[token] = {"atts": [att], "ts": now, "group": group}
    actions = _file_actions(att)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(lbl, callback_data=f"file:{code}:{token}") for code, (lbl, _) in actions.items()],
        [InlineKeyboardButton("❌ Abaikan", callback_data=f"file:skip:{token}")],
    ])
    await reply(msg, "File diterima. Mau diapakan?", reply_markup=kb)
    return True


async def on_export_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Tombol pilihan dataset dari tool export: eksekusi langsung tanpa AI (0 token)."""
    from bot.auth import get_user_id, get_user_role, require_auth
    from db.export import fetch_export_data
    from tools.export import _resolve_format
    from utils.export import build_google_sheet, build_xlsx

    query = update.callback_query
    await query.answer()
    if not await require_auth(update):
        return
    dataset = query.data.split(":", 1)[1]
    user_id = get_user_id(update)
    role = get_user_role(update.effective_user.id) or "user"
    await query.edit_message_text("⏳ Menyiapkan export...")
    try:
        data = await asyncio.to_thread(fetch_export_data, dataset, user_id=user_id, role=role)
        n = data["total_rows"]
        if not n:
            await query.edit_message_text("Data kosong, tidak ada yang di-export.")
            return
        if _resolve_format(None, get_google_scopes(user_id)) == "gsheet":
            url = await asyncio.to_thread(build_google_sheet, user_id, data["title"], data["sheets"])
            await query.edit_message_text(f"✅ Export {dataset} ({n} baris).\n🔗 {url}")
            return
        bio = await asyncio.to_thread(build_xlsx, data["sheets"])
        await query.message.reply_document(document=bio, filename=data["filename"], caption=f"Export {dataset} ({n} baris)")
        await query.edit_message_text(f"✅ Export {dataset} ({n} baris) dikirim.")
    except Exception as e:
        log.error("gagal export %s: %s", dataset, e)
        await query.edit_message_text(f"Gagal export: {e}")


async def on_file_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from bot.auth import get_user_id, get_user_role, require_auth
    from bot.finance import onboarding_keyboard
    from db.finance_settings import get_settings

    query = update.callback_query
    await query.answer()
    if not await require_auth(update):
        return
    _, code, token = query.data.split(":", 2)
    entry = context.user_data.get("files", {}).pop(token, None)
    if code == "skip" or entry is None:
        await query.edit_message_text("Dibatalkan." if entry else "File kedaluwarsa. Kirim ulang filenya.")
        return

    user_id = get_user_id(update)
    actions = _file_actions(entry["atts"][0])
    if code not in actions:
        return
    await query.edit_message_text(f"⏳ {actions[code][0]}...")
    role = get_user_role(update.effective_user.id)
    chat_id = query.message.chat.id
    for att in entry["atts"]:
        try:
            name, mime = _file_meta(att)
            data = await _download(att)
            # hash file jadi external_id: struk yang sama terkirim 2x otomatis dilewati index anti-dobel
            ext = "file:" + hashlib.sha256(data).hexdigest()[:16]
            instruction = actions[code][1].replace("{ext}", ext)
            content = await to_content(data, name, mime, instruction)
            if code == "rcpt" and get_settings(user_id) is None:
                context.user_data["fin_pending_text"] = (content, time.time())
                await reply(query.message, "Kamu belum mengatur buku kas & kategori keuangan. Mau pakai pengaturan standar atau atur dulu?", reply_markup=onboarding_keyboard())
                return
            text_reply, pending = await run_agent(
                user_id, content, role=role, chat_id=chat_id, history_text=f"[lampiran: {name}] {actions[code][0]}",
            )
            await _send_result(query.message, text_reply, pending)
        except Exception as e:
            log.error("gagal proses file: %s", e)
            await reply(query.message, f"Gagal memproses file: {e}")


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
    app.add_handler(CallbackQueryHandler(on_file_button, pattern=r"^file:"))
    app.add_handler(CallbackQueryHandler(on_export_button, pattern=r"^exp:"))
