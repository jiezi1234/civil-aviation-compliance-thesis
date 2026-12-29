from types import SimpleNamespace
import unittest
from check_dialogue_references import sample
from qa_dev import followup, references


class LocalRead(unittest.TestCase):
    def setUp(self):
        first = "甲单位应当每三年至少组织一次综合性演练。"
        body = first+"综合性演练可以与其他演练合并实施。每年组织单项演练。"
        self.row = sample("A","第一条",body)
        self.sources = SimpleNamespace(clause=lambda uid:self.row)
        self.handle, = references.handles(self.sources,[references.excerpt(self.row,"E2",0,len(first))])

    def test_followup_within_verified_clause(self):
        for q, term in [("那由谁负责？","甲单位"),("多久一次？","三年"),
                        ("E2 可以合并实施吗？","合并实施"),("单项演练多久一次？","每年")]:
            with self.subTest(q=q):
                out = followup.query(self.sources, self.handle, q)
                self.assertEqual(out["status"],"source_only")
                self.assertEqual(out["citations"][0]["ref"],"E2")
                self.assertIn(term, out["citations"][0]["focus"])
                references.handles(self.sources,out["citations"])

    def test_no_evidence(self):
        for q in ["有没有例外？","跑道的长度呢？"]:
            out = followup.query(self.sources, self.handle, q)
            self.assertEqual(out["status"],"empty")
            self.assertEqual(out["decision"]["action"],"insufficient_evidence")
            self.assertIn("只核对了",out["answer"])
            self.assertNotIn("clarification",out)
            self.assertFalse(out["citations"])
