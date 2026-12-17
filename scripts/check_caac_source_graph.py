"""Validate the full source projection and deliberately adversarial lookup cases."""
from contextlib import closing
import json
import sqlite3
import unittest

import caac_source_graph as s


class SourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = s.readonly()
        cls.addClassCleanup(cls.db.close)
        cls.uid = "caac-flfg-20151029_2777:F001:81e3a25cb7a6:U00033"
        cls.row = s.get_clause(cls.db, cls.uid)

    def test_full_graph(self):
        report = s.verify(self.db)
        self.assertEqual(report["logical_sha256"], "adfc0bebb2f5679cbd8d4c70d683549a4e5e29728b06f4bd54f83aba8d850f9a")
        self.assertEqual(report["article_sha256"], s.file_sha(s.ART / "条文集.jsonl"))
        self.assertEqual(report["review"], {"pending": 18222})
        self.assertEqual(report["same_text"], dict(groups=916, units=1832))
        self.assertEqual(report["ambiguous_title_label"], 670)

    def test_read_only(self):
        with self.assertRaises(sqlite3.OperationalError):
            self.db.execute("INSERT INTO clause DEFAULT VALUES")

    def test_no_published_business_edges(self):
        tags = {r[0] for r in self.db.execute("SELECT DISTINCT kind FROM source_edges")}
        self.assertEqual(tags, {"CONTAINS", "FILE_AT_SOURCE"})
        self.assertEqual(self.db.execute("SELECT count(*) FROM citation_hint").fetchone()[0], 1329)

    def test_every_chunk_on_pinned_body(self):
        sql = """SELECT p.*,u.body_text FROM piece p JOIN clause u ON u.unit_id=p.parent_id"""
        count = 0
        for x in self.db.execute(sql):
            count += 1
            quote = x["body_text"][x["evidence_start"]:x["evidence_end"]]
            self.assertEqual(s.digest(quote), x["quote_sha256"])
        self.assertEqual(count, 28982)

    def test_context_never_added_to_quote(self):
        key = self.db.execute("SELECT chunk_id FROM piece WHERE context_end>0 LIMIT 1").fetchone()[0]
        result = s.read_piece(self.db, key)
        self.assertGreater(len(result["context_only"]), 0)
        self.assertGreaterEqual(result["evidence"]["span"][0], len(result["context_only"]))

    def test_ambiguous_and_missing(self):
        t = "交通运输部关于修改《定期国际航空运输管理规定》的决定"
        result = s.lookup(self.db, "第一条", title=t)
        self.assertEqual(result["status"], "ambiguous")
        self.assertNotIn("evidence", result)
        self.assertEqual(len({x["doc_version_id"] for x in result["candidates"]}), 2)
        for r in result["candidates"]:
            result = s.lookup(self.db, "第一条", title=t, version=r["doc_version_id"])
            self.assertEqual(result["evidence"]["unit_id"], r["unit_id"])
        self.assertEqual(s.lookup(self.db, "第一条", title=t, version="bad")["status"], "missing")
        with self.assertRaises(s.Invalid):
            s.lookup(self.db, "第一条")

    def test_same_file_citation_is_a_hint(self):
        result = s.lookup(self.db, "第三十条", version=self.row["doc_version_id"])
        self.assertEqual(result["status"], "source_only")
        hint, = result["hints"]
        self.assertEqual(hint["reason"], "pending")
        self.assertEqual(hint["quote"], "本法第二十九条")
        next_row = s.get_clause(self.db, hint["target"])
        self.assertEqual(next_row["label"], hint["target_label"])
        self.assertEqual(next_row["doc_version_id"], self.row["doc_version_id"])

    def test_unresolved_and_self(self):
        hints = list(s.citations("本法第一条、本法第二条，本法第三条至第五条。", "a",
                                 {"第一条": "a", "第三条": "b", "第五条": "c"}))
        self.assertEqual([x[-2:] for x in hints], [(None, "self"), (None, "missing_in_carrier"), ("b", "pending")])

    def test_all_recovered_have_raw_intervals(self):
        x = [json.loads(r[0]) for r in self.db.execute("SELECT lineage FROM clause")]
        rows = [r for r in x if r["candidate_id"]]
        self.assertEqual(len(rows), 10)
        self.assertTrue(all(r["raw_start"] < r["raw_end"] and len(r["raw_slice_sha256"]) == 64 for r in rows))

    def test_wrong_evidence_rejected(self):
        for triplet in [(-1, 1, "甲"), (False, 1, "甲"), (0, 2, "甲"), (0, 1, "乙"), (1, 1, ""), (0, 9, "甲乙")]:
            with self.assertRaises(s.Invalid):
                s.span("甲乙", *triplet)
        for key in ["", self.uid + "x"]:
            with self.assertRaises(s.Invalid):
                s.get_clause(self.db, key)
        with self.assertRaises(s.Invalid):
            s.verify_file(dict(self.row, file_sha256="0"*64))
        with self.assertRaises(s.Invalid):
            s.verify_file(dict(self.row, path="../elsewhere"))

    def test_header_drift_blocked(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(s.SCHEMA)
            seen = {}
            row = ("A", "标题", "FLFG", None, "有效", "url")
            self.assertTrue(s.insert_once(db, "publication", row, seen))
            self.assertFalse(s.insert_once(db, "publication", row, seen))
            with self.assertRaises(s.Invalid):
                s.insert_once(db, "publication", (*row[:-1], "modified"), seen)


if __name__ == "__main__":
    unittest.main()
