import asyncio
import json
import logging
import os
import re

from telegram import Update
from telegram.ext import Application

log = logging.getLogger(__name__)


async def serve_webhook(app: Application, token: str, listen_port: int, webhook_url: str | None):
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
        (rf"/{re.escape(token)}", WebhookHandler),
        (r"/tick", TickHandler),
    ])
    async with app:
        await app.start()
        if webhook_url:
            await app.bot.set_webhook(f"{webhook_url.rstrip('/')}/{token}")
        server.listen(listen_port, address="0.0.0.0")
        log.info("bot mulai webhook di port %s", listen_port)
        await asyncio.Event().wait()
