import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bson import ObjectId
from pymongo.errors import DuplicateKeyError


class _FakeCollection:
    def __init__(self, unique_ext: bool = False):
        self.docs: list[dict] = []
        self.unique_ext = unique_ext

    def _match(self, doc: dict, filt: dict) -> bool:
        for k, v in filt.items():
            if isinstance(v, dict):
                val = doc.get(k)
                if "$gte" in v and not (val >= v["$gte"]):
                    return False
                if "$lt" in v and not (val < v["$lt"]):
                    return False
            elif doc.get(k) != v:
                return False
        return True

    def find_one(self, filt: dict):
        for d in self.docs:
            if self._match(d, filt):
                return dict(d)
        return None

    def find(self, filt: dict):
        res = [dict(d) for d in self.docs if self._match(d, filt)]

        class _Cursor(list):
            def sort(self, key, direction):
                super().sort(key=lambda x: x.get(key), reverse=(direction < 0))
                return self

            def limit(self, n):
                return _Cursor(self[:n])

        return _Cursor(res)

    def find_one_and_update(self, filt: dict, update: dict, upsert: bool = False, return_document=None):
        doc = self.find_one(filt)
        if doc is None and upsert:
            doc = {"_id": ObjectId(), **update.get("$setOnInsert", {})}
            self.docs.append(doc)
        return dict(doc) if doc else None

    def insert_one(self, doc: dict):
        if self.unique_ext and "external_id" in doc:
            for d in self.docs:
                if d.get("user_id") == doc.get("user_id") and d.get("external_id") == doc["external_id"]:
                    raise DuplicateKeyError("duplicate external_id")
        new_doc = {"_id": ObjectId(), **doc}
        self.docs.append(new_doc)
        return SimpleNamespace(inserted_id=new_doc["_id"])

    def update_one(self, filt: dict, update: dict):
        for d in self.docs:
            if self._match(d, filt):
                for k, v in update.get("$set", {}).items():
                    self._set_path(d, k, v)
                for k, v in update.get("$push", {}).items():
                    self._get_path(d, k).append(v)
                return SimpleNamespace(matched_count=1)
        return SimpleNamespace(matched_count=0)

    def update_many(self, filt: dict, update: dict):
        count = 0
        for d in self.docs:
            if self._match(d, filt):
                for k, v in update.get("$set", {}).items():
                    self._set_path(d, k, v)
                count += 1
        return SimpleNamespace(matched_count=count)

    def delete_one(self, filt: dict):
        for i, d in enumerate(self.docs):
            if self._match(d, filt):
                self.docs.pop(i)
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    def delete_many(self, filt: dict):
        before = len(self.docs)
        self.docs = [d for d in self.docs if not self._match(d, filt)]
        return SimpleNamespace(deleted_count=before - len(self.docs))

    def count_documents(self, filt: dict) -> int:
        return sum(1 for d in self.docs if self._match(d, filt))

    def aggregate(self, pipeline: list[dict]):
        docs = self.docs
        for stage in pipeline:
            if "$match" in stage:
                docs = [d for d in docs if self._match(d, stage["$match"])]
            elif "$group" in stage:
                buckets: dict[tuple, dict] = {}
                for d in docs:
                    key = (d["type"], d["category"])
                    b = buckets.setdefault(key, {"_id": {"type": d["type"], "category": d["category"]}, "total": 0, "count": 0})
                    b["total"] += d["amount"]
                    b["count"] += 1
                docs = list(buckets.values())
            elif "$sort" in stage:
                docs = sorted(docs, key=lambda x: x["total"], reverse=True)
        return docs

    @staticmethod
    def _get_path(d: dict, path: str):
        cur = d
        for p in path.split("."):
            cur = cur[p]
        return cur

    @staticmethod
    def _set_path(d: dict, path: str, val):
        parts = path.split(".")
        cur = d
        for p in parts[:-1]:
            cur = cur[p]
        cur[parts[-1]] = val


class TestFinanceDb(unittest.TestCase):
    def setUp(self):
        self.fake_db = {
            "finance_settings": _FakeCollection(),
            "transactions": _FakeCollection(unique_ext=True),
        }
        self.uid = str(ObjectId())
        self.patcher = patch("db.db.get_db", return_value=self.fake_db)
        self.patcher.start()
        # also patch imported get_db references in modules
        import db.finance_settings as fs
        import db.transactions as tx
        self.fs = fs
        self.tx = tx
        self.p1 = patch.object(fs, "get_db", return_value=self.fake_db)
        self.p2 = patch.object(tx, "get_db", return_value=self.fake_db)
        self.p1.start()
        self.p2.start()

    def tearDown(self):
        self.p1.stop()
        self.p2.stop()
        self.patcher.stop()

    def test_settings_rename_and_delete_flow(self):
        s = self.fs.ensure_default_settings(self.uid)
        self.assertEqual(s["books"], ["pribadi"])
        ok, key = self.fs.add_book(self.uid, "Kasir Toko")
        self.assertTrue(ok)
        self.assertEqual(key, "kasir_toko")

        res = self.tx.record_transactions(self.uid, [
            {"book": "kasir_toko", "type": "income", "amount": 500000, "category": "omset", "note": "Shift 1"},
            {"type": "expense", "amount": 25000, "category": "kucing", "note": "Whiskas"},
        ])
        self.assertEqual(len(res["inserted"]), 2)

        ok, new_book = self.fs.rename_book(self.uid, "kasir_toko", "kasir")
        self.assertTrue(ok)
        self.assertEqual(new_book, "kasir")
        kasir_tx = self.tx.list_transactions(self.uid, book="kasir")
        self.assertEqual(len(kasir_tx), 1)

        # delete_category needs confirmation when transactions exist, then moves to lainnya
        chk = self.fs.delete_category(self.uid, "expense", "kucing", mode="check")
        self.assertTrue(chk["needs_confirm"])
        self.assertEqual(chk["count"], 1)
        moved = self.fs.delete_category(self.uid, "expense", "kucing", mode="move")
        self.assertTrue(moved["ok"])
        lainnya_tx = self.tx.list_transactions(self.uid, category="lainnya")
        self.assertEqual(len(lainnya_tx), 1)

        # locked category cannot be deleted
        locked = self.fs.delete_category(self.uid, "expense", "lainnya", mode="move")
        self.assertFalse(locked["ok"])

    def test_external_id_dedupe_and_summary(self):
        self.fs.ensure_default_settings(self.uid)
        r1 = self.tx.record_transactions(self.uid, [
            {"type": "expense", "amount": 50000, "category": "pulsa", "source": "email", "external_id": "gmail:abc"},
            {"type": "expense", "amount": 50000, "category": "pulsa", "source": "email", "external_id": "gmail:abc"},
            {"type": "income", "amount": 1000000, "category": "gaji"},
        ])
        self.assertEqual(len(r1["inserted"]), 2)
        self.assertEqual(r1["skipped"], ["gmail:abc"])

        summary = self.tx.summarize_transactions(self.uid)
        self.assertEqual(summary["total_income"], 1000000)
        self.assertEqual(summary["total_expense"], 50000)
        self.assertEqual(summary["balance"], 950000)

    def test_finance_tool_record_and_correction_buttons(self):
        import json
        from tools import run_tool

        self.fs.ensure_default_settings(self.uid)
        self.fs.add_book(self.uid, "kasir")

        pending: list[dict] = []
        raw = run_tool(
            "finance",
            {
                "action": "record",
                "items": [{"type": "expense", "amount": 20000, "category": "belanja", "note": "Plastik"}],
            },
            pending,
            user_id=self.uid,
        )
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertEqual(data["inserted_count"], 1)
        self.assertEqual(len(pending), 1)
        self.assertTrue(any(cb.startswith("fin:tx_move:") for _, cb in pending[0]["buttons"]))

        # When ask_book_on_ambiguous is enabled and book is omitted, tool asks instead of saving
        self.fs.set_ask_book(self.uid, True)
        raw2 = run_tool(
            "finance",
            {
                "action": "record",
                "items": [{"type": "expense", "amount": 15000, "category": "makan_minum"}],
            },
            [],
            user_id=self.uid,
        )
        self.assertIn("error", json.loads(raw2))

    def test_batch_validated_before_insert(self):
        self.fs.ensure_default_settings(self.uid)
        with self.assertRaises(ValueError):
            self.tx.record_transactions(self.uid, [
                {"type": "expense", "amount": 1000, "category": "belanja"},
                {"type": "expense", "amount": 2000, "category": "tidak_ada"},
            ])
        self.assertEqual(self.tx.list_transactions(self.uid), [])

    def test_unknown_names_need_confirmation_then_commit(self):
        import json
        from tools import run_tool
        from tools.finance import commit_pending, take_pending

        pending: list[dict] = []
        raw = run_tool(
            "finance",
            {"action": "record", "items": [{"type": "expense", "amount": 800000, "category": "cicilan", "book": "toko"}]},
            pending,
            user_id=self.uid,
        )
        self.assertTrue(json.loads(raw)["needs_confirmation"])
        self.assertEqual(self.tx.list_transactions(self.uid), [])
        token = pending[0]["buttons"][0][1].split(":")[2]
        payload = take_pending(token, self.uid)
        self.assertIsNone(take_pending(token, self.uid))
        res = commit_pending(self.uid, payload, create=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["inserted"][0]["book"], "toko")
        self.assertIn("cicilan", self.fs.get_settings(self.uid)["categories"]["expense"])

    def test_summary_is_per_book(self):
        import json
        from tools import run_tool

        self.fs.ensure_default_settings(self.uid)
        self.fs.add_book(self.uid, "kasir")
        self.tx.record_transactions(self.uid, [
            {"type": "income", "amount": 100, "category": "gaji"},
            {"type": "income", "amount": 900, "category": "omset", "book": "kasir"},
        ])
        out = json.loads(run_tool("finance", {"action": "summary", "period": "all"}, [], user_id=self.uid))
        self.assertEqual(out["per_buku"]["pribadi"]["balance"], 100)
        self.assertEqual(out["per_buku"]["kasir"]["balance"], 900)

    def test_name_too_long_rejected(self):
        self.fs.ensure_default_settings(self.uid)
        ok, _ = self.fs.add_book(self.uid, "x" * 30)
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
