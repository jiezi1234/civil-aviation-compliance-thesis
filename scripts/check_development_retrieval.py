"""Offline tests for corpus isolation, Chinese full text, fusion, and recovery."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import caac_source_graph as sg
from qa_dev import answer, paths
from qa_dev.agent_contract import Search
from qa_dev.agent_tools import Toolset
from qa_dev.corpus import WIDTH
from qa_dev.development import DevelopmentCorpus, read_pieces
from qa_dev.development_index import DevelopmentIndex, fuse
from qa_dev.flow import Question
from qa_dev.keywords import Keywords, query_terms
from qa_dev.provider import ProviderError
from qa_dev.vector_cache import VectorCache, prepare


class RetrievalChecks(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(TemporaryDirectory()))
        self.rows = {}
        self.pieces = {}
        for uid, title, label, body in (
            ("a", "运输测试规则", "第十二条", "第一段。航班延误时提供餐食和住宿。"),
            ("b", "关于修改《运输测试规则》的决定", "第十二条", "关于旅客运输的补充说明。"),
            ("c", "运行说明", "第１２１．３条", "发动机飞行试验。"),
            ("d", "机场规定", "第二条", "制作公告的机场人员。"),
        ):
            self.rows[uid] = dict(unit_id=uid, title=title, label=label, body_text=body,
                                  body_sha256=sg.digest(body), doc_version_id=uid, file_sha256=uid,
                                  source_id=uid, url="https://example.invalid")
            self.pieces[uid] = dict(unit_id=uid, start=0, end=len(body), text=title+" "+label+" "+body,
                                    body_sha256=sg.digest(body), doc_version_id=uid, file_sha256=uid)
        self.base = SimpleNamespace(rows=self.rows, pieces=self.pieces, release="x"*64,
                                    pilot=SimpleNamespace(pieces={}), samples={})
        self.kw = Keywords(self.base, self.dir/"test.sqlite3")
        self.signature = self.kw.build()

    def test_chinese_keywords_and_query_operators(self):
        self.kw.verify(self.signature)
        self.assertEqual(self.kw.search("航班延误 餐食 住宿")[0]["unit_id"], "a")
        self.assertEqual(self.kw.search("飞行中发生发动机异常")[0]["unit_id"], "c")
        self.assertEqual(self.kw.search("如何制作南瓜面包"), [])
        self.assertEqual(self.kw.search("发动机", allowed={"a"}), [])
        self.assertEqual(self.kw.search('""" * - () :'), [])
        self.assertLessEqual(len(query_terms("".join(chr(i) for i in range(20000, 20500)))), 96)

    def test_wrong_release_and_tampering(self):
        self.base.release = "other"
        with self.assertRaises(sg.Invalid):
            self.kw.verify(self.signature)
        with self.kw.path.open("ab") as f:
            f.write(b"changed")
        with self.assertRaises(sg.Invalid):
            self.kw.verify(self.signature)

    def test_both_channels_contribute_and_repeated_ids_do_not_vote_twice(self):
        def h(uid):
            return dict(unit_id=uid, chunk_id=uid, score=1)
        hits = fuse([h("a"),h("c"),h("c")], [h("b"),h("c")])
        self.assertEqual([h["unit_id"] for h in hits], ["c","a","b"])
        self.assertEqual((hits[0]["vector"],hits[0]["keyword"]),(2,2))
        self.assertLess(hits[0]["score"],2)

    def test_exact_document_and_versions(self):
        expanded = object.__new__(DevelopmentCorpus)
        expanded.addresses = {("运输测试规则","第12条"):["a"],
                              ("关于修改《运输测试规则》的决定","第12条"):["b"],
                              ("运行说明","第121.3条"):["c"]}
        expanded.titles = {k[0] for k in expanded.addresses}
        self.assertEqual(answer.anchor("《运输测试规则》第十二条", expanded), (["a"],None))
        self.assertEqual(answer.anchor("第１２１．３条", expanded), (["c"],None))
        self.assertEqual(answer.anchor("第12条", expanded), ([],"clarify"))
        self.assertEqual(answer.anchor("《未知文件》第十二条", expanded), ([],"empty"))

    def test_projection_only_queries_real_business_seeds(self):
        with patch("qa_dev.paths.imp.connect", side_effect=AssertionError("no roles for expanded IDs")):
            self.assertEqual(paths.live_paths({}, self.base, ["a","c"], Question(question="发动机")), [])

    def test_overflow_reselects_once_without_truncating_or_weakening_evidence(self):
        rows = {f"E{i}":dict(r, span=[0,len(r["body_text"]),r["body_text"]])
                for i, r in enumerate(self.rows.values(),1)}
        too_many = dict(status="found",citations=["E1.1","E2.1","E3.1","E4.1"])
        valid = dict(status="found",citations=["E3.1"])
        with self.assertRaises(answer.TooManyClauses):
            answer.verify(too_many,rows)
        models = Mock()
        models.chat.side_effect = [too_many, valid]
        status, citations = answer.select_development(models, "飞行试验", rows)
        self.assertEqual((status, [c["ref"] for c in citations]), ("source_only", ["E3"]))
        self.assertEqual(models.chat.call_count, 2)
        self.assertEqual(models.chat.call_args_list[0].args[2],models.chat.call_args_list[1].args[2])
        for invalid in (["E8.1"], ["E1.1","E1.1"], ["E1.1","E2.1","E3.1","E9.3"]):
            models.reset_mock()
            models.chat.side_effect = [dict(status="found",citations=invalid)]
            with self.assertRaises(sg.Invalid):
                answer.select_development(models, "飞行试验", rows)
            models.chat.assert_called_once()
        models.reset_mock()
        models.chat.side_effect = [too_many,too_many]
        with self.assertRaises(answer.TooManyClauses):
            answer.select_development(models, "飞行试验", rows)
        self.assertEqual(models.chat.call_count, 2)

    def test_allowed_piece_membership_and_gap_check(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            db.execute("CREATE TABLE piece(parent_id,chunk_id,context_end,evidence_start,evidence_end,quote_sha256)")
            for uid, p in self.pieces.items():
                db.execute("INSERT INTO piece VALUES(?,?,0,0,?,?)", (uid,uid,p["end"],p["body_sha256"]))
            allowed = {"a":self.rows["a"]}
            self.assertEqual(set(read_pieces(db, allowed)), {"a"})
            db.execute("UPDATE piece SET evidence_start=1 WHERE parent_id='a'")
            with self.assertRaises(sg.Invalid):
                read_pieces(db, allowed)
            db.execute("DELETE FROM piece WHERE parent_id='a'")
            with self.assertRaises(sg.Invalid):
                read_pieces(db, allowed)

    def test_resume_uses_content_not_source_ids(self):
        models = Mock()
        models.calls = [dict(usage={"total_tokens":42})]
        models.embed.side_effect = lambda docs: [[0.25]*WIDTH for _ in docs]
        self.pieces["copy"] = dict(self.pieces["a"])
        prepare(self.base,self.dir,models,report=lambda _:None)
        models.embed.assert_called_once()
        self.assertEqual(len(models.embed.call_args.args[0]),4)
        prepare(self.base,self.dir,models,report=lambda _:None)
        models.embed.assert_called_once()
        with closing(sqlite3.connect(self.dir/"vectors.sqlite3")) as db:
            cache = VectorCache(db)
            db.execute("UPDATE vectors SET sha='bad'")
            with self.assertRaises(sg.Invalid):
                cache.read(self.pieces["b"]["text"])

    def test_embedding_outage_retains_keywords_but_not_in_vector_experiment(self):
        idx = object.__new__(DevelopmentIndex)
        idx.keywords, idx.corpus = self.kw, self.base
        idx.chunks = {uid:[uid] for uid in self.rows}
        models = Mock()
        models.embed.side_effect = ProviderError("RateLimitError_429")
        source = SimpleNamespace(base=self.base, explorer=None, release=self.base.release)
        query = "航班延误餐食住宿"
        tools = Toolset(source, idx, {}, models, Question(question=query))
        result = tools.search_clauses(Search(query=query))
        self.assertEqual(result["hits"][0]["unit_id"], "a")
        self.assertEqual((result["backend"],tools.degraded), ("fts5","vector_unavailable"))
        tools = Toolset(source, idx, {}, models, Question(question=query, mode="vector"))
        with self.assertRaises(ProviderError):
            tools.search_clauses(Search(query=query))


if __name__ == "__main__":
    unittest.main()
