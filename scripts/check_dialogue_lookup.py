import unittest

from check_dialogue_reports import dev_sources
from qa_dev import dialogue, local_lookup, references
from qa_dev.facts import Turn


class Queries(unittest.TestCase):
    def setUp(self):
        self.sources = dev_sources()
        self.base = self.sources.base
        self.base.rows = {r["unit_id"]:r for r in self.base.records.values()}

    def test_exact_clause(self):
        row = self.base.records["form"]
        q = f'《{row["title"]}》{row["label"]}原文是什么？'
        r = local_lookup.lookup(self.base,q)
        self.assertEqual(r["status"],"source_only")
        self.assertEqual(r["citations"][0]["text"], row["body_text"])
        self.assertEqual(local_lookup.lookup(self.base,"《不存在》第二十八条")["status"],"empty")

    def test_keywords_remain_unconfirmed(self):
        r = local_lookup.lookup(self.base,"签字确认表由谁上传？")
        self.assertEqual(r["status"], "clarify")
        self.assertTrue(r["choices"])
        self.assertTrue(any(c["unit_id"] == self.base.records["form"]["unit_id"] for c in r["citations"]))
        references.handles(self.sources,r["citations"])
        self.assertEqual(local_lookup.lookup(self.base,"南瓜面包怎么制作")["status"],"empty")

    def test_only_replay_misses_are_eligible(self):
        t = Turn(revision=0,message="签字确认表由谁上传？")
        for mode,error,want in [("online","cache_miss","unavailable"),("replay","timeout","unavailable"),
                                 ("replay","cache_miss","clarify")]:
            def run(q):
                return references.result("unavailable","不可用",model_mode=mode,trace=[dict(error=error)])
            state,reply = dialogue.transition(self.sources,{},t,run)
            self.assertEqual(reply["status"],want)
            if want=="clarify":
                self.assertEqual(reply["route"],"local_lookup")
                _,r = dialogue.transition(self.sources,state,Turn(revision=1,message="E1"),run)
                self.assertEqual(r["status"],"source_only")
