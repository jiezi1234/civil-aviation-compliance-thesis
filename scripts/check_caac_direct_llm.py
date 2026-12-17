"""Read-only contract tests for the fourth panel direct comparison."""
import asyncio
import json
import unittest

import caac_direct_score as sc

d, ev = sc.direct, sc.ev


class Indexing(unittest.TestCase):
    def test_same_text_at_two_positions(self):
        issues = []
        text = "提交后再次提交"
        self.assertEqual(sc.span(text, ["提交",2], issues), (5,7,"提交"))
        self.assertEqual(sc.span(text, "提交", issues), (-1,-1,"提交"))
        self.assertEqual(issues, ["occurrence"])

    def test_no_repair(self):
        issues = []
        self.assertEqual(sc.span("填报申请表", "填报表", issues), (-1,-1,"填报表"))
        self.assertEqual(sc.span("提出申请", ["提出",0], issues), (-1,-1,"提出"))
        self.assertEqual(issues, ["not_literal", "occurrence"])

    def test_no_reply_and_invalid_json(self):
        self.assertEqual(sc.parse("", {"reply":None})[0], [])
        self.assertEqual(sc.parse("", {"reply":"{", "usage":{"finish":"length"}}),
                         ([], [], ["truncated", "invalid_json"]))

    def test_duplicate_actions_preserved(self):
        event = dict(kind="要求", focus="申请")
        pred, groups, issues = sc.parse("依法申请", dict(usage=dict(finish="stop"),
                                    reply=json.dumps(dict(events=[event, event]))))
        self.assertEqual((len(pred), groups, issues), (2, [], []))
        ref = dict(reference=pred[:1], sample_id="X")
        self.assertEqual(sc.evaluate(ref,pred)["scores"]["action"]["fp"], 1)

    def test_explicit_groups_only(self):
        flat = ["甲","乙"]
        event = dict(kind="要求",focus="报告",conditions=flat)
        def parse(value):
            return sc.parse("甲或乙应报告",dict(reply=json.dumps(dict(events=[value])),usage=dict(finish="stop")))
        plain = parse(event)
        nested = parse(dict(event,conditions=[{"any":flat}]))
        self.assertEqual(plain[0], nested[0])
        self.assertFalse(plain[1])
        self.assertEqual(nested[1][0]["logic"], "any")
        self.assertEqual(nested[1][0]["members"], [(0,1,"甲"),(2,3,"乙")])


class Panel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.replies, cls.usage = asyncio.run(d.run())
        cls.result = d.load(sc.RESULT)
        cls.refs = d.load(d.v.LABELS)
        cls.panel = d.load(d.v.PANEL)["samples"]
        cls.old = d.load(d.v.OUT/"分阶段评分.json")["current"]

    def test_frozen_input(self):
        lock = d.load(d.LOCK)
        self.assertEqual(len(lock["requests"]), 24)
        for s in self.panel:
            message = d.payload(s["job"])["messages"]
            self.assertEqual(len(message), 2)
            data = json.loads(message[1]["content"])
            self.assertEqual(set(data), {"title", "label", "text", "context_only"})
            self.assertEqual(data["text"], s["job"]["targets"][0]["text"])
            self.assertEqual(data["context_only"],
                        [dict(role=x["role"],text=x["text"]) for x in s["job"]["context_only"]])
            self.assertEqual(message[0]["content"], d.PROMPT)

    def test_budget(self):
        lock = d.load(d.LOCK)
        with d.closing(d.base.rr.read_db(d.DB)) as db:
            self.assertLessEqual(sum(d.flash.totals(db))+lock["baseline_spend"],lock["budget"])
            self.assertEqual(db.execute("SELECT count(distinct sample) FROM calls").fetchone()[0], 24)
            self.assertEqual(self.usage["calls"], 24)
            self.assertTrue(all(x["usage"]["finish"]=="stop" for x in self.replies))

    def test_unchanged_denominators(self):
        for k, n in (("action",87),("complete",87),("relation",228)):
            for stage in ("hybrid","direct"):
                s = self.result[stage][k]
                self.assertEqual(s["tp"]+s["fn"], n)

    def test_empty_responses_still_score(self):
        rows = [dict(sc.evaluate(ref, []), groups=[]) for ref in self.refs["samples"]]
        self.assertEqual(ev.score.summary(rows)["relation"]["fn"],228)
        self.assertFalse(any(x["passed"] for x in sc.probes(self.refs,rows)))

    def test_same_scoring(self):
        for r, ref in zip(self.old, self.refs["samples"], strict=True):
            stats = sc.evaluate(ref, r["predicted"])
            self.assertEqual(stats["scores"], r["scores"])

    def test_group_requires_logic_and_members(self):
        perfect = [dict(sample_id=r["sample_id"],predicted=r["reference"],groups=[])
                   for r in self.refs["samples"]]
        def n():
            return sum(x["passed"] for x in sc.probes(self.refs,perfect))
        self.assertEqual(n(),32)
        for test in self.refs["probes"]:
            if test["test"]=="group":
                row = next(r for r in perfect if r["sample_id"]==test["sample"])
                for i in test["indices"]:
                    row["groups"].append(dict(logic=test["logic"], members=test["members"], event=i))
        self.assertEqual(n(),35)
        g = next(x for r in perfect for x in r["groups"])
        g["members"] = list(reversed(g["members"]))
        self.assertEqual(n(),34)

    def test_preserve_every_event(self):
        for r, result in zip(self.replies, self.result["rows"], strict=True):
            events = json.loads(r["reply"])["events"]
            self.assertEqual(len(events), len(result["predicted"]))
            self.assertEqual(r["sample_id"], result["sample_id"])

    def test_no_guessed_offsets(self):
        for sample, row in zip(self.panel, self.result["rows"], strict=True):
            text = sample["job"]["targets"][0]["text"]
            for e in row["predicted"]:
                for a,b,w in [e["focus"]] + [t for k in sc.FIELDS for t in e[k]]:
                    self.assertTrue((a,b)==(-1,-1) or (0<=a<b<=len(text) and text[a:b]==w))

    def test_replay(self):
        actual = sc.analyze(self.replies, self.usage)
        self.assertEqual(json.loads(json.dumps(actual)), self.result)
        self.assertEqual(len(self.result["probes"]), 35)
        self.assertTrue(all(p["interval"]["draws"]==5000 for p in self.result["paired"].values()))


if __name__ == "__main__":
    unittest.main()
