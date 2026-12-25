import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from bot.auth import get_user_id, require_role
from bot.chat import reply
from db.profile import get_profile
from db.usage import get_used_tokens
from db.users import get_user_by_telegram, update_user
from tools.profile import format_cv
from utils.cv_pdf import build_cv_pdf

log = logging.getLogger(__name__)


def _format_profile(user: dict, used_today: int, career_profile: dict | None = None) -> str:
    google = user.get("google") or {}
    google_text = f"Terhubung ({google.get('email', '-')})" if google else "Belum terhubung"
    username = f"@{user['username']}" if user.get("username") else "-"
    limit = int(user.get("daily_token_limit") or 0)
    remaining = max(limit - used_today, 0)
    cv_text = (career_profile or {}).get("headline") or "Belum ada (ketik /cv untuk panduan)"
    return (
        f"Profil Akun\n"
        f"• Nama: {user.get('name', '-')}\n"
        f"• Username: {username}\n"
        f"• Role: {user.get('role', 'user')}\n"
        f"• Status: {user.get('status', '-')}\n"
        f"• Kuota Token Hari Ini: {used_today:,} / {limit:,} (sisa {remaining:,})\n"
        f"• Google: {google_text}\n"
        f"• Profil CV: {cv_text}"
    )


@require_role("admin", "user")
async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = get_user_by_telegram(update.effective_user.id)
    if not user:
        await reply(update.message, "Akun admin aktif (belum memiliki dokumen di koleksi users).")
        return
    used_today = get_used_tokens(user["_id"])
    career_profile = get_profile(user["_id"])
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("✏️ Ubah Nama", callback_data="prof:edit_name")]])
    await reply(update.message, _format_profile(user, used_today, career_profile), reply_markup=kb)


@require_role("admin", "user")
async def cv_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("📥 Unduh template CV (PDF)", callback_data="cv:tpl")]])
    await reply(update.message, format_cv(get_profile(get_user_id(update))), reply_markup=kb)

@require_role("admin", "user")
async def on_cv_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = get_user_id(update)
    user = get_user_by_telegram(update.effective_user.id) or {}
    pdf = build_cv_pdf(get_profile(user_id), name=user.get("name", ""))
    await query.message.reply_document(
        document=pdf, filename="template_cv.pdf",
        caption="Template CV (1 halaman, ramah ATS). Isi bagian [..], simpan, lalu kirim balik ke sini.",
    )

@require_role("admin", "user")
async def on_profile_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    action = query.data.split(":", 1)[1]
    if action == "edit_name":
        context.user_data["prof_step"] = "awaiting_name"
        await query.edit_message_text("Masukkan nama baru kamu (ketik dan kirim):")


async def handle_profile_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Tangani input ubah nama dari /profile. Return True jika pesan sudah ditangani."""
    if context.user_data.get("prof_step") != "awaiting_name":
        return False
    if update.message is None or update.effective_user is None:
        return False

    name = (update.message.text or "").strip()
    if not name or len(name) > 60:
        await reply(update.message, "Nama harus 1–60 karakter. Coba ketik lagi:")
        return True

    context.user_data.pop("prof_step", None)
    user = get_user_by_telegram(update.effective_user.id)
    if not user or not update_user(user["_id"], name=name):
        await reply(update.message, "Gagal mengubah nama: akun tidak ditemukan.")
        return True

    await reply(update.message, f"Nama berhasil diubah menjadi: {name}")
    return True


def register(app: Application) -> None:
    app.add_handler(CommandHandler("profile", profile_cmd))
    app.add_handler(CommandHandler("cv", cv_cmd))
    app.add_handler(CallbackQueryHandler(on_cv_button, pattern=r"^cv:"))
    app.add_handler(CallbackQueryHandler(on_profile_button, pattern=r"^prof:"))
