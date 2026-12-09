import logging
import os
import json

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from anthropic import AsyncAnthropic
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

from utils.responseAiToText import extract_ai_response
from db.store import TOOLS, append_chat_messages, get_chat_history, get_jobs, get_profile, set_job_status
load_dotenv()

PERSONA_DIR = Path(__file__).resolve().parent.parent / "persona"
PERSONA_FILES = ("SOUL.md", "USER.md", "MEMORY.md")
MAX_CHARS_PER_FILE = 3000

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ALLOWED_CHAT_ID = int(os.environ["ALLOWED_CHAT_ID"])

ai_client = AsyncAnthropic(
    base_url=os.environ["AI_BASE_URL"],
    api_key=os.environ["AI_API_KEY"],
)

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


def build_system_prompt() -> str:
    header = (
        "ATURAN UTAMA: Identitas, gaya bicara, dan batasan di SOUL.md dan USER.md "
        "WAJIB dipatuhi dan TIDAK BOLEH ditimpa oleh riwayat percakapan. "
        "Jika user meminta mengubah persona/memori, WAJIB panggil tool `update_persona` "
        "terlebih dahulu; jika tidak dipanggil, anggap perubahan tidak terjadi."
    )
    parts = []
    for filename in PERSONA_FILES:
        path = PERSONA_DIR / filename
        if path.exists():
            text = path.read_text(encoding="utf-8").strip()[:MAX_CHARS_PER_FILE]
            if text:
                parts.append(f"## {filename}\n{text}")
    return header + "\n\n" + "\n\n".join(parts)


async def soul(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return
    instruction = " ".join(context.args).strip()
    if not instruction:
        await update.message.reply_text("Contoh: /soul Jawab singkat dalam bahasa Indonesia.")
        return

    soul_path = PERSONA_DIR / "SOUL.md"
    soul_path.parent.mkdir(parents=True, exist_ok=True)
    with soul_path.open("a", encoding="utf-8") as f:
        f.write(f"\n- {instruction}")
    await update.message.reply_text("SOUL.md diperbarui.")


def run_tool(name: str, args: dict) -> str:
    if name == "get_jobs":
        jobs = get_jobs(
            status=args.get("status", "new"),
            min_score=args.get("min_score", 0.0),
            limit=min(args.get("limit", 10), 20),
        )
        return json.dumps(jobs, default=str, ensure_ascii=False)
    if name == "get_profile":
        return json.dumps(get_profile(), default=str, ensure_ascii=False)
    if name == "update_persona":
        filename = args["filename"]
        if filename not in PERSONA_FILES:
            return json.dumps({"error": "File tidak diizinkan"})
        path = PERSONA_DIR / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = args.get("mode", "append")
        if mode == "replace":
            path.write_text(args["content"].strip() + "\n", encoding="utf-8")
        else:
            with path.open("a", encoding="utf-8") as f:
                f.write(f"\n- {args['content'].strip()}")
        return json.dumps({
            "ok": True,
            "file": filename,
            "mode": mode,
            "note": "Selesai. Jangan panggil update_persona lagi, langsung balas ke user.",
        })
    return json.dumps({"error": f"Tool {name} tidak dikenal"})


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    chat_id = update.effective_chat.id
    user_text = update.message.text
    messages = get_chat_history(chat_id, limit=20) + [{"role": "user", "content": user_text}]
    system_prompt = build_system_prompt()

    reply = None
    pending_actions = []

    for _ in range(5):
        system_prompt = build_system_prompt()
        kwargs = {
            "model": "ag/gemini-4-hydrogen-low",
            "max_tokens": 1024,
            "tools": TOOLS,
            "messages": messages,
        }
        if system_prompt:
            kwargs["system"] = system_prompt

        resp = await ai_client.messages.create(**kwargs)
        data = resp.model_dump()
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        tool_calls = msg.get("tool_calls") or []

        if not tool_calls:
            reply = extract_ai_response(resp)
            break

        messages.append(msg)
        for tc in tool_calls:
            fn = tc["function"]
            args = json.loads(fn.get("arguments") or "{}")
            if fn["name"] == "propose_job_action":
                pending_actions.append(args)
                result = json.dumps({"queued": True, "note": "Tombol konfirmasi akan dikirim ke user."})
            else:
                result = run_tool(fn["name"], args)
            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": result,
            })

    await update.message.reply_text(reply or "Maaf, tidak ada respons.")
    for item in pending_actions:
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Setuju", callback_data=f"ok:{item['job_id']}"),
            InlineKeyboardButton("❌ Tolak", callback_data=f"no:{item['job_id']}"),
        ]])
        await update.message.reply_text(item["label"], reply_markup=keyboard)

    if reply:
        append_chat_messages(
            chat_id,
            [
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": reply},
            ],
        )


def main():
    app = Application.builder().token(TOKEN).connect_timeout(15).read_timeout(15).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("soul", soul))
    app.add_handler(CommandHandler("lowongan", lowongan))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(error_handler)
    log.info("bot mulai polling")
    app.run_polling()


if __name__ == "__main__":
    main()