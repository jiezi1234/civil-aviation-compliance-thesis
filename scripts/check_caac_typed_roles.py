"""Typed selectors must be disjoint and independently replayable from the locked ledger."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from contextlib import closing
import unittest

import caac_typed_roles as t
import caac_open_audit as audit
import caac_condition_preview as cp
from caac_typed_roles import sg, ox, pack, read
from check_caac_open_extract import make


def parse(packet, use=None, skip=None, add=None):
    body = dict(use=use or {}, skip=skip or [], add=add or [])
    return t.decode(packet, pack(body), t.request_id(packet))


class TypedSelectors(unittest.TestCase):
    def setUp(self):
        text = "甲应当报送材料。乙应当保存材料。"
        self.p = make(text, [("要求",[3,5,"报送"],"normalized")],
                      [([0,1,"甲"],"inventory"),([5,7,"材料"],"inventory")])

    def test_tags_disjoint(self):
        events = parse(self.p, {"A01":dict(actors=["T01"],materials=["T02"])})
        self.assertTrue(events["accounted"])
        event, = events["events"]
        self.assertEqual(event["focus"], [3,5,"报送"])
        self.assertEqual(event["actors"],[[0,1,"甲"]])
        self.assertEqual(event["materials"],[[5,7,"材料"]])

    def test_reject_number_collision(self):
        for tag in [1, False, ["要求",1], "A01", "T99", "G01"]:
            e, = parse(self.p,{"A01":{"actors":[tag]}})["events"]
            self.assertFalse(e["actors"])
            self.assertTrue(e["issues"])
        bad = parse(self.p, {"T01":{}})
        self.assertFalse(bad["accounted"])
        self.assertFalse(bad["events"])

    def test_add_without_suggested_action_or_term(self):
        r = parse(self.p, skip=["A01"], add=[dict(kind="要求", focus="保存", actors=["乙"],
                materials=[dict(text="材料",occ=2)])])
        self.assertTrue(r["accounted"])
        self.assertEqual(r["events"][0]["materials"],[[13,15,"材料"]])
        self.assertEqual(r["events"][0]["focus"],[11,13,"保存"])

    def test_unknown_or_conflicting_skip(self):
        r = parse(self.p, {"A01":{}}, ["A01"])
        self.assertFalse(r["accounted"])
        self.assertFalse(r["events"])
        self.assertFalse(parse(self.p,skip=["A01","A01"])["accounted"])
        with self.assertRaises(sg.Invalid):
            parse(self.p,skip=[True])

    def test_ambiguous_and_missing_modal(self):
        v = parse(self.p, {"A01":dict(modal="应当",actors=["T01"])})
        self.assertIsNone(v["events"][0]["modal"])
        self.assertEqual(v["events"][0]["issues"][0][0],"modal")
        self.assertEqual(v["events"][0]["actors"],[[0,1,"甲"]])

    def test_fragment_overlap_quarantined(self):
        r = parse(self.p,{"A01":dict(conditions=["甲应当报送材料"],actors=["T01"])})
        self.assertFalse(r["events"][0]["conditions"])
        self.assertTrue(r["events"][0]["issues"])

    def test_conflicting_connector(self):
        text = "有下列情形之一的，应当提交：（一）甲；（二）乙。"
        i = text.index("提交")
        p = make(text,[("要求",[i,i+2,"提交"],"normalized")])
        r = parse(p, {"A01":dict(conditions=["G01"],logic="all")})
        self.assertEqual(r["events"][0]["issues"][0][1],"group_scope")
        r = parse(p, {"A01":dict(conditions=["G01"],logic="any")})
        self.assertFalse(r["events"][0]["issues"])
        self.assertEqual(len(r["events"][0]["conditions"]),2)

    def test_duplicate_and_truncated(self):
        for s,finish in [('{"use":{"A01":{},"A01":{}},"skip":[],"add":[]}',"stop"),
                         ('{"use":{},"skip":[],"add":[]}',"length")]:
            with self.assertRaises(sg.Invalid):
                t.decode(self.p,s,t.request_id(self.p),finish)

    def test_stale(self):
        q = deepcopy(self.p)
        q["source"]["unit_id"] = "different"
        with self.assertRaises(sg.Invalid):
            t.decode(q,"{}",t.request_id(self.p))


class Analysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig = read(cp.OLD)
        cls.before = read(t.pilot.INPUT)
        cls.after = read(t.REPLIES)
        cls.samples = cp.build_records(cls.before,cls.after,cls.orig)

    def test_locked_replay_both_arms(self):
        results = audit.analyze(*asyncio.run(audit.replay()))
        self.assertEqual(pack(results),pack(read(audit.RESULT)))
        self.assertLess(results["total_yuan"],results["cap_yuan"])
        self.assertEqual(results["diagnostics"]["typed"]["accounted"],24)
        self.assertEqual(sum(results["transition"].values()),228)

    def test_no_numeric_overwrite(self):
        r = read(audit.RESULT)
        self.assertEqual(r["numeric_forms"],dict(action_id=16,triple=43,pair_numeric=34))
        self.assertEqual([r["stats"][stage]["relation"]["tp"] for stage in audit.ORDER],[108,7,137])
        self.assertEqual(r["diagnostics"]["typed"]["new_actions"],0)

    def test_bounded_replacement(self):
        edits = []
        for sid, seq in self.samples.items():
            for r in seq:
                if not r["change"]:
                    self.assertEqual(r["original"],r["draft"])
                    continue
                original = deepcopy(r["original"])
                original["conditions"] = r["draft"]["conditions"]
                self.assertEqual(original,r["draft"])
                self.assertEqual(r["change"]["state"],"pending")
                edits.append(sid)
        self.assertEqual(edits,["Q11","Q11","Q11","Q13"])

    def test_cannot_infer_scope(self):
        sid = "Q11"
        f = self.samples[sid][0]
        packet = self.before["samples"][sid]["packet"]
        new = self.after["samples"][sid]
        self.assertIsNotNone(cp.select_list(packet,f["original"],f["modal"],new))
        for attr,val in [("logic","all"),("groups",[]),("conditions",[])]:
            r = deepcopy(new)
            for x in r["events"]:
                x[attr] = val
            self.assertIsNone(cp.select_list(packet,f["original"],f["modal"],r))
        self.assertIsNone(cp.select_list(packet,f["original"],None,new))
        self.assertIsNone(cp.select_list(packet,f["original"],f["modal"],dict(new,accounted=False)))

    def test_external_condition_is_never_discarded(self):
        f = self.samples["Q11"][0]
        extra = deepcopy(f["original"])
        extra["conditions"].append([0,1,"第"])
        self.assertIsNone(cp.select_list(self.before["samples"]["Q11"]["packet"],extra,
                                         f["modal"],self.after["samples"]["Q11"]))

    def test_graph_backed(self):
        with closing(sg.readonly()) as db:
            out = cp.project(db,self.samples)
        self.assertEqual(pack(out),pack(read(cp.GRAPH)))
        self.assertEqual(len(out["quarantined"]),12)
        self.assertEqual(len(out["changes"]),4)
        self.assertTrue(all(x["review_status"]=="pending" for x in out["nodes"].values()))
        self.assertTrue(all(x["review_status"]=="pending" for x in out["edges"].values()))

    def test_comparison(self):
        r = cp.evaluate(self.samples)
        self.assertEqual(pack(r),pack(read(cp.COMPARISON)))
        self.assertEqual(r["stats"]["relation"]["tp"],126)
        self.assertEqual(r["stats"]["complete"]["tp"],26)
        self.assertEqual(sum(g["ok"] for g in r["groups"]),4)


if __name__=="__main__":
    unittest.main()
