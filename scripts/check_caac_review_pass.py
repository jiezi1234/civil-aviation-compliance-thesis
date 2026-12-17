"""Structural checks for the independent review of the 24 fixed Q drafts."""
import asyncio
from copy import deepcopy
import json
import unittest

import caac_review_score as score
import caac_review_decode as extra

c = score.c


def reply(events, finish="stop"):
    return dict(reply=json.dumps(dict(events=events)),usage=dict(finish=finish))


class Evidence(unittest.TestCase):
    def test_duplicate_mentions_need_choice(self):
        text = "甲申报，乙申报"
        raw = [dict(kind="要求",focus="申报")]
        info = c.audit(text,raw)
        self.assertTrue(info["flagged"])
        self.assertEqual(info["refs"],{"@1":["申报",1],"@2":["申报",2]})
        revised = c.decode(text,raw,reply([dict(kind="要求",focus="@2")]),info)
        self.assertEqual(revised["predicted"][0]["focus"], (5,7,"申报"))
        self.assertEqual(revised["alerts"],[[]])
        unchanged = c.decode(text,raw,reply(raw),info)
        self.assertEqual(unchanged["predicted"][0]["focus"],(-1,-1,"申报"))

    def test_bad_id_and_unattested_text(self):
        text = "甲申报"
        raw = [dict(kind="要求",focus="申报")]
        out = c.decode(text,raw,reply([dict(kind="要求",focus="@17",actors=["乙"])]),c.audit(text,raw))
        self.assertEqual(out["alerts"], [["focus.not_literal","actors.not_literal"]])
        self.assertEqual(out["predicted"][0]["focus"][0],-1)

    def test_overlapping_roles(self):
        result = c.audit("每月申报",[dict(kind="要求",focus="每月申报",times=["每月"])])
        self.assertIn("times.overlaps_action",result["alerts"][0])

    def test_correct_and_reversed_groups(self):
        text = "甲或乙需申报"
        def group(items):
            return c.audit(text,[dict(kind="要求",focus="申报",conditions=[{"any":items}])])
        self.assertFalse(group(["甲","乙"])["flagged"])
        self.assertTrue(group(["乙","甲"])["flagged"])

    def test_shared_subject_is_not_a_duplicate_event(self):
        text = "甲申报并登记"
        rows = [dict(kind="要求",focus=w,actors=["甲"]) for w in ("申报","登记")]
        self.assertFalse(c.audit(text,rows)["flagged"])
        self.assertEqual(c.audit(text,rows[:1]*2)["alerts"],[["same_action"],["same_action"]])

    def test_failure_retains_draft(self):
        text = "甲申报"
        raw = [dict(kind="要求",focus="申报")]
        for rec in (dict(reply=None),reply([],finish="length"),reply({}),
                    dict(reply="{",usage=dict(finish="stop"))):
            item = c.decode(text,raw,rec,c.audit(text,raw))
            self.assertTrue(item["fallback"])
            self.assertEqual(item["expanded"],raw)

    def test_empty_decision_means_no_predictions(self):
        text = "甲申报"
        raw = [dict(kind="要求",focus="申报")]
        item = c.decode(text,raw,reply([]),c.audit(text,raw))
        self.assertIsNone(item["fallback"])
        self.assertFalse(item["predicted"])

    def test_verify_group_numbering(self):
        text = "乙或丙时甲申报"
        raw = [dict(kind="错误",focus="不存在"),
               dict(kind="要求",focus="申报",conditions=[{"any":["乙","丙"]}])]
        item = c.decode(text,raw,reply(raw),c.audit(text,raw))
        ref = dict(sample_id="X",reference=item["predicted"][1:])
        primary = score.select(ref,item)
        verified = score.select(ref,item,True)
        self.assertEqual(primary["scores"]["action"]["fp"],1)
        self.assertEqual(verified["scores"]["action"]["fp"],0)
        self.assertEqual(verified["groups"][0]["event"],0)
        self.assertEqual(primary["groups"][0]["event"],1)


class EmbeddedCodes(unittest.TestCase):
    def test_resolve_only_the_identified_occurrence(self):
        refs = {"@1":["乙",2]}
        log = []
        self.assertEqual(extra.embedded("甲乙，甲乙",refs,"甲@1",log),["甲乙",2])
        self.assertEqual(log[0]["span"],[3,5,"甲乙"])

    def test_no_searching_another_occurrence(self):
        refs = {"@1":["甲",1]}
        self.assertEqual(extra.embedded("甲丁，甲乙",refs,"@1乙",[]),"@1乙")

    def test_conflicting_identifiers_rejected(self):
        refs = {"@1":["甲",1],"@2":["乙",2]}
        log = []
        self.assertEqual(extra.embedded("甲乙，甲乙",refs,"@1@2",log),"@1@2")
        self.assertEqual(log[0]["state"],"conflicting_positions")

    def test_replay_separate_from_frozen_scores(self):
        original = score.RESULT.read_bytes()
        self.assertEqual(json.loads(json.dumps(extra.replay())), c.load(extra.SUPPLEMENT))
        self.assertEqual(score.RESULT.read_bytes(),original)


class ReviewPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reviews,cls.usage = asyncio.run(c.run())
        cls.saved = c.load(score.RESULT)
        cls.details = c.load(score.AUDIT)
        cls.lock = c.load(c.LOCK)
        cls.panel = c.load(c.v.PANEL)["samples"]

    def test_source_and_draft_only(self):
        for (sid,body,info,rec),sample in zip(self.reviews,self.panel,strict=True):
            self.assertEqual(sid,sample["sample_id"])
            content = json.loads(body["messages"][1]["content"])
            self.assertEqual(set(content),{"title","label","context_only","text","draft","alerts","choices"})
            self.assertEqual(content["text"],sample["job"]["targets"][0]["text"])
            self.assertEqual(c.audit(content["text"],content["draft"]),info)
            self.assertEqual(body["messages"][0]["content"],c.PROMPT)
            self.assertEqual(rec["key"],self.lock["requests"][sid])

    def test_draft_source_is_original(self):
        with c.closing(c.d.base.rr.read_db(c.d.DB)) as db:
            raw = {x["sample"]:json.loads(x["reply"])["events"] for x in db.execute("SELECT * FROM calls")}
        self.assertEqual(raw,{x["sample_id"]:x["draft"] for x in self.details})

    def test_budget(self):
        with c.closing(c.d.base.rr.read_db(c.DB)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM calls").fetchone()[0],24)
            self.assertEqual(db.execute("SELECT COUNT(DISTINCT sample) FROM calls").fetchone()[0],24)
            self.assertEqual(self.usage["calls"],24)
            self.assertLessEqual(sum(c.flash.totals(db))+self.lock["draft_cost"],self.lock["limit"])

    def test_same_denominators(self):
        for s in self.saved["stats"].values():
            for k,n in (("action",87),("relation",228),("complete",87)):
                self.assertEqual(s[k]["tp"]+s[k]["fn"],n)
        for probes in self.saved["probes"].values():
            self.assertEqual(len(probes),35)

    def test_flagged_simulation_uses_original_gate(self):
        original = c.load(c.sc.RESULT)["rows"]
        for i,r in enumerate(self.saved["rows"]["flagged_only"]):
            flagged = r["sample_id"] in self.lock["flagged"]
            self.assertEqual(flagged,self.details[i]["flagged"])
            expected = self.saved["rows"]["C"][i] if flagged else original[i]
            self.assertEqual(r,expected)

    def test_no_unlocated_admission(self):
        for sample,row in zip(self.panel,self.saved["rows"]["verified"],strict=True):
            text = sample["job"]["targets"][0]["text"]
            for item in row["predicted"]:
                self.assertIn(item["kind"],("要求","后果"))
                for a,b,t in [item["focus"]]+[s for k in c.sc.FIELDS for s in item[k]]:
                    self.assertTrue(0<=a<b<=len(text) and text[a:b]==t)

    def test_replay(self):
        snapshot = deepcopy(self.reviews)
        summary,records = score.analyze(self.reviews,self.usage)
        self.assertEqual(snapshot,self.reviews)
        self.assertEqual(json.loads(json.dumps(summary)),self.saved)
        self.assertEqual(json.loads(json.dumps(records)),self.details)
        for key,delta in summary["comparisons"].items():
            self.assertEqual(delta["paired"]["relation"]["interval"]["draws"],5000,key)


if __name__=="__main__":
    unittest.main()
