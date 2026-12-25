import logging
import os
from functools import wraps

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from bot.chat import reply
from db.users import (
    Role,
    clear_google_tokens,
    create_pending_telegram_user,
    ensure_admin_telegram_user,
    get_google_refresh_token,
    get_user,
    get_user_by_telegram,
    is_approved_telegram,
    set_user_status,
)
from utils.google_oauth import build_auth_url, clear_token_cache, decrypt_token, revoke_token

log = logging.getLogger(__name__)

ALLOWED_CHAT_ID = int(os.environ["ALLOWED_CHAT_ID"])

_HELP_TEXT = (
    "Tinggal chat aja langsung (teks, foto struk, atau voice):\n"
    "• Catat & rekap keuangan + scan mutasi Gmail\n"
    "• Export laporan ke Excel / CSV / PDF / Word\n"
    "• Cek & atur Gmail / Google Calendar\n"
    "• Cari lowongan sesuai CV & lihat yang paling cocok\n"
    "• Bikin jadwal otomatis & atur gaya bot\n\n"
    "Shortcut gratis (0 token):\n"
    "/keuangan · /jadwal · /profile · /login · /logout\n"
    "/cv — panduan isi CV & hasil baca CV (kirim file CV dulu)\n"
    "/lowongan_baru [lokasi] — cari lowongan baru\n"
    "/lowongan — lowongan paling cocok · /skor — hitung ulang kecocokan\n\n"
    "Cara cari lowongan:\n"
    "1. Kirim CV (PDF/DOCX). Cek hasil bacanya lewat /cv, atau ambil template CV-nya dari tombol di /cv\n"
    "2. Ketik /lowongan_baru atau /lowongan_baru Jakarta untuk kota tertentu\n"
    "3. Pencarian memakan beberapa menit. Setiap tahap dikabari di chat. Jika terhenti, tekan ▶️ Lanjut\n"
    "4. Lihat hasilnya lewat /lowongan\n\n"
    "Catatan:\n"
    "• Pemindaian email besar dilanjutkan lewat tombol ▶️ Lanjut 100 atau ⏩ Lanjut sampai selesai\n"
    "• Kuota token harian hanya terpakai saat chat dengan AI, foto, voice, dan pemindaian email\n"
    "• Menu /keuangan, /cv, /lowongan, dan /skor tidak memakai token"
)


def is_allowed(update: Update) -> bool:
    if update.effective_chat is None or update.effective_user is None:
        return False
    return update.effective_chat.id == ALLOWED_CHAT_ID or is_approved_telegram(update.effective_user.id)


def is_allowed_chat(chat_id: int) -> bool:
    if chat_id == ALLOWED_CHAT_ID or is_approved_telegram(chat_id):
        return True
    log.warning("tombol ditekan dari chat tidak dikenal %s", chat_id)
    return False


def get_user_role(
    telegram_id: int,
    approve_role: Role | tuple[Role, ...] | None = None,
) -> Role | bool | None:
    """Deteksi role user. Jika approve_role diisi, return True/False apakah role diizinkan."""
    if telegram_id == ALLOWED_CHAT_ID:
        role: Role | None = "admin"
    else:
        user = get_user_by_telegram(telegram_id)
        role = user.get("role", "user") if user and user.get("status") == "approved" else None

    if approve_role is None:
        return role
    if role is None:
        return False
    allowed = (approve_role,) if isinstance(approve_role, str) else approve_role
    return role in allowed


def get_user_id(update: Update) -> str:
    tg_id = update.effective_user.id
    user = get_user_by_telegram(tg_id)
    return user["_id"] if user else str(tg_id)


async def _deny(update: Update, text: str, reply_markup=None) -> None:
    if update.callback_query is not None:
        await update.callback_query.answer(text, show_alert=True)
        return
    if update.effective_message is not None:
        await reply(update.effective_message, text, reply_markup=reply_markup)


async def require_auth(update: Update, roles: tuple[Role, ...] | None = None) -> bool:
    """Pastikan user approved dan (jika diisi) punya role yang diizinkan."""
    if update.effective_chat is None or update.effective_user is None:
        return False
    if update.callback_query is None and update.effective_message is None:
        return False

    tg_user = update.effective_user
    role = get_user_role(tg_user.id)
    if role is not None:
        if roles and role not in roles:
            log.warning("akses role ditolak untuk %s (role=%s, butuh=%s)", tg_user.id, role, roles)
            await _deny(update, "Maaf, kamu tidak punya izin untuk fitur ini.")
            return False
        return True

    user = get_user_by_telegram(tg_user.id)
    if user:
        status = user.get("status")
        msg = "Pendaftaran kamu masih menunggu persetujuan admin." if status == "pending" else "Maaf, akses kamu ditolak."
        await _deny(update, msg)
        return False

    log.warning("user belum terdaftar %s mencoba akses", tg_user.id)
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("📝 Daftar", callback_data=f"reg:{tg_user.id}")]])
    await _deny(update, "Kamu belum terdaftar. Silakan daftar dulu untuk memakai bot ini.", reply_markup=kb)
    return False


def require_role(*roles: Role):
    """Decorator middleware untuk membatasi handler Telegram berdasarkan role."""
    def decorator(fn):
        @wraps(fn)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
            if not await require_auth(update, roles=roles or None):
                return
            return await fn(update, context, *args, **kwargs)
        return wrapper
    return decorator


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return
    await reply(update.message, _HELP_TEXT)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return
    await reply(update.message, _HELP_TEXT)


async def _request_admin_approval(context: ContextTypes.DEFAULT_TYPE, user: dict) -> None:
    """Kirim tombol persetujuan ke admin. Hapus/ganti pemanggilan ini jika ingin auto-approve."""
    username = user.get("username") or ""
    handle = f"@{username}" if username else "-"
    admin_text = (
        f"User baru mendaftar:\n"
        f"Nama: {user.get('name', '')}\n"
        f"Username: {handle}\n"
        f"TG ID: {user.get('telegram_id')}"
    )
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Approve", callback_data=f"uok:{user['_id']}"),
        InlineKeyboardButton("❌ Reject", callback_data=f"uno:{user['_id']}"),
    ]])
    await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=admin_text, reply_markup=kb)


async def on_register_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    tg_user = query.from_user
    target_tg_id = int(query.data.split(":", 1)[1])
    if tg_user.id != target_tg_id:
        return

    if get_user_by_telegram(tg_user.id):
        await query.edit_message_text("Kamu sudah terdaftar.")
        return

    context.user_data["reg_step"] = "awaiting_name"
    await query.edit_message_text("Masukkan nama kamu (ketik dan kirim):")


async def handle_registration_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Tangani input nama saat registrasi. Return True jika pesan sudah ditangani."""
    if context.user_data.get("reg_step") != "awaiting_name":
        return False
    if update.message is None or update.effective_user is None:
        return False

    name = (update.message.text or "").strip()
    if not name or len(name) > 60:
        await reply(update.message, "Nama harus 1–60 karakter. Coba ketik lagi:")
        return True

    context.user_data["reg_step"] = "confirm"
    context.user_data["reg_name"] = name
    tg_id = update.effective_user.id
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("📤 Kirim Pendaftaran", callback_data=f"reg_send:{tg_id}"),
        InlineKeyboardButton("✏️ Ubah Nama", callback_data=f"reg:{tg_id}"),
    ]])
    await reply(update.message, f"Nama: {name}\nKirim pendaftaran ke admin?", reply_markup=kb)
    return True


async def on_register_send(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    tg_user = query.from_user
    target_tg_id = int(query.data.split(":", 1)[1])
    if tg_user.id != target_tg_id:
        return

    name = context.user_data.pop("reg_name", None) or tg_user.full_name or ""
    context.user_data.pop("reg_step", None)
    username = tg_user.username or ""

    created = create_pending_telegram_user(tg_user.id, username, name)
    await query.edit_message_text("Pendaftaran dikirim. Tunggu persetujuan admin.")
    if created:
        await _request_admin_approval(context, created)


@require_role("admin")
async def on_approval_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    action, user_id = query.data.split(":", 1)
    status = "approved" if action == "uok" else "rejected"

    user = get_user(user_id)
    if not user or not set_user_status(user_id, status):
        await query.edit_message_text(f"{query.message.text}\n\nGagal: user tidak ditemukan.")
        return

    log.info("user %s -> %s oleh admin", user_id, status)
    await query.edit_message_text(f"{query.message.text}\n\nStatus: {status}")

    tg_id = user.get("telegram_id")
    if tg_id:
        msg = (
            "Akun kamu sudah disetujui! Kirim /help untuk melihat fitur."
            if status == "approved"
            else "Maaf, pendaftaran kamu ditolak."
        )
        try:
            await context.bot.send_message(chat_id=tg_id, text=msg)
        except Exception as e:
            log.warning("gagal kirim notif approval ke %s: %s", tg_id, e)


def login_preset_keyboard(full_only: bool = False) -> InlineKeyboardMarkup:
    full = InlineKeyboardButton("✏️ Akses Penuh", callback_data="glogin:full")
    if full_only:
        return InlineKeyboardMarkup([[full]])
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔒 Baca Saja", callback_data="glogin:read"), full]])


@require_role("admin", "user")
async def login_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await reply(
        update.message,
        "Pilih tingkat akses Google (Gmail, Calendar, Drive, Sheets, Docs & Slides):",
        reply_markup=login_preset_keyboard(),
    )


@require_role("admin", "user")
async def on_login_preset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    preset = query.data.split(":", 1)[1]

    tg_user = query.from_user
    user = get_user_by_telegram(tg_user.id)
    if not user and tg_user.id == ALLOWED_CHAT_ID:
        user = ensure_admin_telegram_user(tg_user.id, tg_user.username or "", tg_user.full_name or "Admin")
    if not user:
        await query.edit_message_text("Akun tidak ditemukan.")
        return

    url = build_auth_url(user["_id"], preset=preset)
    label = "Baca Saja" if preset == "read" else "Akses Penuh"
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"🔗 Login Google ({label})", url=url)]])
    await query.edit_message_text("Klik tombol di bawah untuk menghubungkan akun Google kamu:", reply_markup=kb)


@require_role("admin", "user")
async def logout_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = get_user_by_telegram(update.effective_user.id)
    if not user:
        await reply(update.message, "Akun Google belum terhubung.")
        return
    enc = get_google_refresh_token(user["_id"])
    if not enc:
        await reply(update.message, "Akun Google belum terhubung.")
        return

    try:
        revoke_token(decrypt_token(enc))
    except Exception:
        pass
    clear_google_tokens(user["_id"])
    clear_token_cache(user["_id"])
    await reply(update.message, "✅ Akun Google berhasil diputus.")


def register(app: Application) -> None:
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("login", login_cmd))
    app.add_handler(CommandHandler("logout", logout_cmd))
    app.add_handler(CallbackQueryHandler(on_login_preset, pattern=r"^glogin:"))
    app.add_handler(CallbackQueryHandler(on_register_button, pattern=r"^reg:"))
    app.add_handler(CallbackQueryHandler(on_register_send, pattern=r"^reg_send:"))
    app.add_handler(CallbackQueryHandler(on_approval_button, pattern=r"^(uok|uno):"))
