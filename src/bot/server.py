import asyncio
import html
import json
import logging
import os
import re

from telegram import Update
from telegram.ext import Application

from db.users import get_user, save_google_tokens
from utils.google_oauth import encrypt_token, exchange_code, get_user_email, verify_state

log = logging.getLogger(__name__)


async def serve_http(app: Application, token: str, listen_port: int, webhook_url: str | None):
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

    class GoogleCallbackHandler(tornado.web.RequestHandler):
        async def get(self):
            err = self.get_argument("error", None)
            if err:
                self.set_status(400)
                self.write(f"<h3>Login dibatalkan: {html.escape(err)}</h3>")
                return

            code = self.get_argument("code", "")
            state = self.get_argument("state", "")
            user_id = verify_state(state)
            if not code or not user_id:
                self.set_status(400)
                self.write("<h3>Link login tidak valid atau sudah kedaluwarsa. Jalankan /login lagi di Telegram.</h3>")
                return

            try:
                tokens = await asyncio.to_thread(exchange_code, code)
                refresh_token = tokens.get("refresh_token")
                if not refresh_token:
                    self.set_status(400)
                    self.write("<h3>Refresh token tidak diterima. Coba /login ulang.</h3>")
                    return
                email = await asyncio.to_thread(get_user_email, tokens["access_token"])
                scopes = (tokens.get("scope") or "").split()
                if not save_google_tokens(user_id, email, encrypt_token(refresh_token), scopes):
                    self.set_status(404)
                    self.write("<h3>User tidak ditemukan.</h3>")
                    return
            except Exception as e:
                log.error("gagal proses OAuth callback: %s", e)
                self.set_status(500)
                self.write("<h3>Gagal menghubungkan akun Google.</h3>")
                return

            user = get_user(user_id)
            tg_id = (user or {}).get("telegram_id")
            if tg_id:
                try:
                    await app.bot.send_message(
                        chat_id=tg_id,
                        text=f"✅ Akun Google ({email}) berhasil terhubung!",
                    )
                except Exception as e:
                    log.warning("gagal kirim notif OAuth ke %s: %s", tg_id, e)

            bot_username = getattr(app.bot, "username", None) or "asisten_mahfudz_bot"
            bot_url = f"https://t.me/{bot_username}"
            safe_url = html.escape(bot_url, quote=True)
            self.write(
                f'<html><head><meta http-equiv="refresh" content="1;url={safe_url}"></head>'
                f'<body><h3>✅ Akun Google ({html.escape(email)}) terhubung!</h3>'
                f'<p><a href="{safe_url}">Klik di sini untuk kembali ke Telegram</a></p>'
                f'</body></html>'
            )

    server = tornado.web.Application([
        (rf"/{re.escape(token)}", WebhookHandler),
        (r"/tick", TickHandler),
        (r"/auth/google/callback", GoogleCallbackHandler),
    ])
    async with app:
        await app.start()
        if webhook_url:
            await app.bot.set_webhook(f"{webhook_url.rstrip('/')}/{token}")
            log.info("bot mulai webhook di port %s", listen_port)
        else:
            await app.updater.start_polling()
            log.info("bot mulai polling + HTTP server di port %s", listen_port)
        server.listen(listen_port, address="0.0.0.0")
        try:
            await asyncio.Event().wait()
        finally:
            if not webhook_url and app.updater.running:
                await app.updater.stop()
            await app.stop()
