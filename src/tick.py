import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup

from agent import run_agent
from db.schedules import get_enabled_schedules, mark_schedule_run
from db.users import get_user, get_user_by_telegram
from db.schedules import get_enabled_schedules, mark_schedule_run, update_schedule

JAKARTA = ZoneInfo("Asia/Jakarta")
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_GRACE_SECONDS = 45 * 60
log = logging.getLogger("tick")


def _due_date(item: dict, now: datetime) -> str | None:
    hh, mm = map(int, item["time"].split(":"))
    days = item.get("days") or []
    for delta in (0, 1):
        d = now.date() - timedelta(days=delta)
        run_date = d.strftime("%Y-%m-%d")
        if item.get("last_run") == run_date:
            continue
        if days and _DAYS[d.weekday()] not in days:
            continue
        sched_dt = datetime(d.year, d.month, d.day, hh, mm, tzinfo=JAKARTA)
        if 0 <= (now - sched_dt).total_seconds() <= _GRACE_SECONDS:
            return run_date
    return None


async def run_due_schedules(force: bool = False, bot: Bot | None = None) -> int:
    schedules = get_enabled_schedules()
    if not schedules:
        return 0

    now = datetime.now(JAKARTA)
    today = now.strftime("%Y-%m-%d")
    due = [(s, today) for s in schedules] if force else [
        (s, d) for s in schedules if (d := _due_date(s, now)) is not None
    ]
    if not due:
        return 0

    tg_bot = bot or Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
    ran = 0
    for item, run_date in due:
        try:
            user = get_user(item["user_id"]) if item.get("user_id") else get_user_by_telegram(item["chat_id"])
            if not user or user.get("status") != "approved":
                log.warning("lewati schedule %s: user tidak terdaftar/approved", item.get("id"))
                continue
            if not (user.get("google") or {}).get("refresh_token_enc"):
                await tg_bot.send_message(
                    chat_id=item["chat_id"],
                    text="⏰ Jadwal dijeda karena akun Google belum terhubung. Kirim /login lalu aktifkan lagi lewat /jadwal.",
                )
                update_schedule(item["id"], user["_id"], enabled=False)
                mark_schedule_run(item["id"], run_date)
                continue
            reply, pending_actions = await run_agent(
                user["_id"], item["prompt"], use_history=False,
                role=user.get("role", "user"), chat_id=item["chat_id"],
            )
            if reply:
                await tg_bot.send_message(chat_id=item["chat_id"], text=reply)
            for act in pending_actions:
                if act.get("document"):
                    await tg_bot.send_document(
                        chat_id=item["chat_id"], document=act["document"], filename=act["filename"], caption=act.get("caption"),
                    )
                    continue
                buttons = act.get("buttons") or [
                    ("✅ Setuju", f"ok:{act['job_id']}"),
                    ("❌ Tolak", f"no:{act['job_id']}"),
                ]
                kb = InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in buttons]])
                await tg_bot.send_message(chat_id=item["chat_id"], text=act["label"], reply_markup=kb)
            mark_schedule_run(item["id"], run_date)
            ran += 1
        except Exception as e:
            log.error("gagal jalankan schedule %s: %s", item.get("id"), e, exc_info=True)
    return ran


if __name__ == "__main__":
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    count = asyncio.run(run_due_schedules(force="--force" in sys.argv))
    log.info("tick selesai: %d jadwal dijalankan", count)
