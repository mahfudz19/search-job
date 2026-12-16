import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

for k in ("AI_BASE_URL", "AI_API_KEY"):
    os.environ.setdefault(k, "x")

from bot import chat  # noqa: E402


def _msg(mid, **kw):
    base = dict(message_id=mid, caption=None, photo=None, document=None, voice=None, audio=None,
                media_group_id=None, text=None, reply_text=AsyncMock())
    return SimpleNamespace(**{**base, **kw})


def _photo():
    return SimpleNamespace(width=800, file_size=1)


def _doc(name, mime="application/octet-stream"):
    return SimpleNamespace(file_name=name, mime_type=mime, file_size=1)


class TestFileIntent(unittest.TestCase):
    def run_intent(self, msg, ctx):
        return asyncio.run(chat._ask_file_intent(SimpleNamespace(message=msg), ctx))

    def test_photo_without_caption_asks_buttons_not_ai(self):
        ctx = SimpleNamespace(user_data={})
        m = _msg(1, photo=[_photo()])
        self.assertTrue(self.run_intent(m, ctx))
        kb = m.reply_text.call_args.kwargs["reply_markup"].inline_keyboard
        data = [b.callback_data for row in kb for b in row]
        self.assertEqual(data, ["file:rcpt:1", "file:desc:1", "file:skip:1"])

    def test_album_prompts_once(self):
        ctx = SimpleNamespace(user_data={})
        m1, m2 = _msg(1, photo=[_photo()], media_group_id="g"), _msg(2, photo=[_photo()], media_group_id="g")
        self.run_intent(m1, ctx)
        self.run_intent(m2, ctx)
        self.assertEqual(m1.reply_text.call_count, 1)
        self.assertEqual(m2.reply_text.call_count, 0)
        self.assertEqual(len(ctx.user_data["files"]["1"]["atts"]), 2)

    def test_caption_voice_and_unsupported(self):
        ctx = SimpleNamespace(user_data={})
        self.assertFalse(self.run_intent(_msg(1, photo=[_photo()], caption="struk"), ctx))
        self.assertFalse(self.run_intent(_msg(2, voice=SimpleNamespace()), ctx))
        zip_msg = _msg(3, document=_doc("a.zip"))
        self.assertTrue(self.run_intent(zip_msg, ctx))
        self.assertIn("belum didukung", zip_msg.reply_text.call_args.args[0])
        self.assertNotIn("3", ctx.user_data.get("files", {}))

    def test_doc_actions_by_type(self):
        cv = _msg(4, document=_doc("cv.pdf"))
        csv = _msg(5, document=_doc("data.csv"))
        ctx = SimpleNamespace(user_data={})
        self.run_intent(cv, ctx)
        self.run_intent(csv, ctx)
        codes = lambda m: [b.callback_data.split(":")[1] for row in m.reply_text.call_args.kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertEqual(codes(cv), ["cv", "sum", "skip"])
        self.assertEqual(codes(csv), ["sum", "skip"])


if __name__ == "__main__":
    unittest.main()
