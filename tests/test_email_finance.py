import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tools.email_finance import (
    _email_finance_recap,
    _drop_manual_dups,
    _is_noise,
    _parse_amount_idr,
    _parse_bca_journal,
)


class EmailFinanceTests(unittest.TestCase):
    def test_parse_amount_idr(self):
        self.assertEqual(_parse_amount_idr("50,000.00"), 50000)
        self.assertEqual(_parse_amount_idr("1.500.000,00"), 1500000)
        self.assertEqual(_parse_amount_idr("125.000"), 125000)

    def test_is_noise(self):
        self.assertTrue(_is_noise("Informasi Transaksi Online - Debit BCA [TIDAK BERHASIL]", "GAGAL"))
        self.assertTrue(_is_noise("Kode OTP", "Kode verifikasi Anda 123456"))
        self.assertFalse(_is_noise("Internet Transaction Journal", "Status : Successful"))

    def test_parse_bca_journal(self):
        body = (
            "Status : Successful\n"
            "Transaction Date : 21 Dec 2026 19:32:40\n"
            "Transaction Type : QRIS Payment\n"
            "Merchant : WARUNG KOPI\n"
            "Total Payment : IDR 45,000.00\n"
        )
        tx = _parse_bca_journal("m1", "Internet Transaction Journal", "BCA <bca@bca.co.id>", body, "pribadi")
        self.assertIsNotNone(tx)
        self.assertEqual(tx["amount"], 45000)
        self.assertEqual(tx["type"], "expense")
        self.assertEqual(tx["external_id"], "gmail:m1")
        self.assertEqual(tx["source"], "email")
        self.assertIn("QRIS Payment", tx["note"])

    def test_category_and_topup(self):
        from tools.email_finance import _TOPUP_RE, _guess_category
        self.assertEqual(_guess_category("QRIS - WARUNG KOPI", ["makan_minum", "lainnya"]), "makan_minum")
        self.assertEqual(_guess_category("QRIS - WARUNG KOPI", ["lainnya"]), "lainnya")
        self.assertTrue(_TOPUP_RE.search("Top Up GoPay berhasil"))
        self.assertFalse(_TOPUP_RE.search("Pembayaran GoFood"))

    def test_drop_manual_dups(self):
        from datetime import datetime, timezone
        day = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
        class _Col:
            def find(self, filt):
                return [{"type": "expense", "amount": 45000, "occurred_at": day.replace(tzinfo=None)}]
        items = [
            {"type": "expense", "amount": 45000, "occurred_at": day},
            {"type": "expense", "amount": 45000, "occurred_at": day},
            {"type": "expense", "amount": 99000, "occurred_at": day},
        ]
        with patch("tools.email_finance._tx_col", return_value=_Col()):
            kept, dropped = _drop_manual_dups("u1", items, day, day)
        self.assertEqual(dropped, 1)
        self.assertEqual([i["amount"] for i in kept], [45000, 99000])

    def test_recap_dedupe_and_two_tier_extraction(self):
        class _FakeTxCol:
            def distinct(self, field, filt):
                return ["gmail:dup1"]

            def find(self, filt):
                return []

        class _FakeAnthropic:
            def __init__(self, **kwargs):
                self.messages = SimpleNamespace(create=self._create)

            def _create(self, **kwargs):
                return SimpleNamespace(
                    model_dump=lambda: {
                        "choices": [{"message": {"content": json.dumps([
                            {"id": "ai1", "type": "expense", "amount": 75000, "category": "makan_minum", "note": "GoFood"}
                        ])}}],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 30},
                    }
                )

        def fake_api(method, path, params=None, body=None, user_id=None):
            if path == "/messages":
                return {"messages": [{"id": "dup1"}, {"id": "bca1"}, {"id": "noise1"}, {"id": "ai1"}]}
            if path == "/messages/bca1":
                return {"payload": {"mimeType": "text/plain", "headers": [
                    {"name": "From", "value": "BCA <bca@bca.co.id>"},
                    {"name": "Subject", "value": "Internet Transaction Journal"},
                ], "body": {"data": "U3RhdHVzIDogU3VjY2Vzc2Z1bApUcmFuc2FjdGlvbiBEYXRlIDogMjEgRGVjIDIwMjYgMTk6MzI6NDAKQW1vdW50IDogSURSIDUwLDAwMC4wMA=="}}}
            if path == "/messages/noise1":
                return {"payload": {"mimeType": "text/plain", "headers": [
                    {"name": "From", "value": "PasporBCA@klikbca.com"},
                    {"name": "Subject", "value": "Informasi Transaksi [TIDAK BERHASIL]"},
                ], "body": {"data": "R0FHQUw="}}}
            if path == "/messages/ai1":
                return {"payload": {"mimeType": "text/plain", "headers": [
                    {"name": "From", "value": "noreply@gopay.co.id"},
                    {"name": "Subject", "value": "Pembayaran Berhasil"},
                    {"name": "Date", "value": "Mon, 21 Dec 2026 19:32:43 +0700"},
                ], "body": {"data": "QmVyaGFzaWwgYmF5YXIgR29Gb29kIFJwIDc1LjAwMA=="}}}
            return {}

        recorded = []
        with (
            patch("tools.email_finance.get_tool_context", return_value={"user_id": "u1", "scopes": ["https://www.googleapis.com/auth/gmail.readonly"]}),
            patch("tools.email_finance.require_scope", return_value=None),
            patch("tools.email_finance._api", side_effect=fake_api),
            patch("tools.email_finance._tx_col", return_value=_FakeTxCol()),
            patch("tools.email_finance._seen_ids", return_value=set()),
            patch("tools.email_finance._mark_seen") as mark,
            patch("tools.email_finance.get_user", return_value={}),
            patch("tools.email_finance.check_quota", return_value=(True, 0)),
            patch("tools.email_finance.ensure_default_settings", return_value={
                "default_book": "pribadi",
                "categories": {"income": ["gaji"], "expense": ["makan_minum", "lainnya"]},
            }),
            patch("tools.email_finance.Anthropic", _FakeAnthropic),
            patch("tools.email_finance.add_usage"),
            patch("tools.email_finance.record_transactions", side_effect=lambda uid, items: recorded.extend(items) or {"inserted": items, "skipped": []}),
            patch("tools.email_finance.summarize_transactions", return_value={"total_income": 0, "total_expense": 125000, "balance": -125000, "by_category": {"expense": {"makan_minum": 75000, "lainnya": 50000}}}),
        ):
            res = _email_finance_recap({"months": 12}, [])

        self.assertEqual(res["scanned_emails"], 4)
        self.assertEqual(res["already_recorded"], 1)
        self.assertEqual(res["skipped_noise"], 1)
        self.assertEqual(res["parsed_regex"], 1)
        self.assertEqual(res["parsed_ai"], 1)
        self.assertEqual(res["newly_inserted"], 2)
        self.assertEqual(len(recorded), 2)
        self.assertEqual(res["remaining_emails"], 0)
        self.assertEqual(sorted(mark.call_args.args[1]), ["ai1", "bca1", "noise1"])


if __name__ == "__main__":
    unittest.main()
