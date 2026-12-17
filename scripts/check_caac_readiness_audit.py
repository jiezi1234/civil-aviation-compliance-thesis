"""Contract tests for the offline Q validation audit."""
from collections import Counter
import json
import unittest

import caac_readiness_audit as a


def example(word, role, start=0):
    return dict(kind="要求", focus=[start,start+len(word),word],
                **{k:[role] if k=="actors" else [] for k in a.FIELDS})


class Scoring(unittest.TestCase):
    def test_duplicate_edges_preserved(self):
        x = example("批准",[0,1,"甲"],1)
        self.assertEqual(a.scores([x],[x,x])["relation"],dict(tp=1,fp=1,fn=0))

    def test_one_to_one_even_for_overlap(self):
        x = example("批准",[0,1,"甲"],1)
        y = example("批准申请",[0,1,"甲"],1)
        self.assertEqual(a.loose([x,y],[y]),dict(tp=1,fp=0,fn=1))

    def test_distinct_positions(self):
        x = example("批准",[0,1,"甲"],1)
        y = example("批准",[0,1,"甲"],4)
        self.assertEqual(a.loose([x],[y])["tp"],0)
        self.assertEqual(a.scores([x],[y])["relation"]["tp"],0)

    def test_grouping_not_implied_by_fields(self):
        x = example("批准",[0,1,"甲"],1)
        self.assertEqual(a.scores([x],[dict(x,logic="unknown")])["complete"]["tp"],1)

    def test_missing_in_question_kept_in_denominator(self):
        x = example("批准",[0,1,"甲"],1)
        self.assertEqual(a.available_fields([x],[])["actors"]["expected"],1)
        self.assertEqual(a.available_fields([x],[dict(x,actors=[])])["actors"]["empty"],1)

    def test_ambiguous_unoffered_cannot_be_selected(self):
        x = example("批准",[0,1,"甲"],1)
        slot = {1:a.anchor(x)}
        for text,want in (("甲批准","literal"),("甲批准甲","unselectable")):
            result = a.explain([x],[dict(x,actors=[])],[],slot,set(),Counter(),set(),text,[])
            self.assertEqual(result[0]["stage"],want)


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.z = a.read(a.FILE)
        cls.stats = a.fourth.read("独立评估统计")["stats"]

    def test_recompute(self):
        before = a.digest(a.FILE)
        self.assertEqual(json.loads(json.dumps(a.data())),self.z)
        self.assertEqual(a.digest(a.FILE),before)

    def test_balance(self):
        z = self.z
        self.assertEqual(sum(z["available"].values()),228)
        self.assertEqual(sum(z["stages"].values()),228)
        self.assertEqual(z["reference_unchanged"],192)
        self.assertEqual(z["stages"]["kept"],self.stats["graph"]["relation"]["tp"])
        self.assertEqual(sum(sum(counts.values()) for counts in z["by_field"].values()),228)

    def test_selector_ledger(self):
        self.assertEqual(self.z["role_calls"],23)
        self.assertEqual(self.z["role_selector_types"],{"int":172})
        for case in self.z["cases"].values():
            for t in case["trace"]:
                if t["chosen"]:
                    self.assertTrue(t["offered"] and t["provided"])

    def test_graph_visibility(self):
        g = self.z["graph"]
        self.assertEqual(set(g["excluded"]) & set(g["samples"]),set())
        self.assertEqual(len(g["samples"])+len(g["excluded"]),24)
        self.assertEqual(g["status"],"pending")
        self.assertEqual(self.stats["graph"]["relation"]["tp"]+self.stats["graph"]["relation"]["fp"],
                         g["scores"]["relation"]["tp"]+g["scores"]["relation"]["fp"]+len(g["missing"]))

    def test_coverage_gates(self):
        for field,x in self.z["questions"]["visible"].items():
            self.assertLessEqual(x.get("action_ok",0),x["expected"])
            self.assertEqual(sum(x.get(k,0) for k in ("empty","exact","different")),x.get("action_ok",0))

    def test_raw_links(self):
        assigned = sum(z["chosen"] for row in self.z["cases"].values() for z in row["trace"])
        self.assertEqual(assigned,self.z["raw_model"]["tp"])
        self.assertEqual(self.z["stages"]["dropped"],sum(self.z["selected_then_lost"].values()))


if __name__=="__main__":
    unittest.main()
