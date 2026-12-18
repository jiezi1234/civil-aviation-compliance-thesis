"""Release policy tests. A successful outcome is exercised only on synthetic fixtures."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import unittest

import caac_evidence_gate as g
from caac_evidence_gate import sg, cp, ox, read


def synthetic(logic="any"):
    text = "甲不得报送"
    event = dict(kind="要求", actors=[[0,1,"甲"]], recipients=[], materials=[], times=[],
                 focus=[3,5,"报送"], modal=[1,3,"不得"], modality="must_not", logic=logic,
                 cue=[5,7,"之一" if logic=="any" else "同时"],
                 conditions=[[7,8,"乙"],[8,9,"丙"]], exceptions=[[9,10,"丁"]])
    card = dict(id="synthetic-test", event=event, threshold=None, qualifiers=[], held=[],
                upstream_reasons=[], issues=[], source=dict(unit_id="synthetic",body_sha256=sg.digest(text)),
                evidence=dict(conditions=[dict(span="u"),dict(span="v")],exceptions=[dict(span="x")]))
    data = g.checklist(card)
    data.update(review_status="approved", reviewer="SYNTHETIC_UNIT_TEST", review_notes="fixture",
                effective_from="2026-01-01", effective_until="2027-01-01",version_basis="fixture/test-only")
    for k in data["fields"]:
        data["fields"][k]="verified_absent" if k in ("recipients","materials","times","threshold","qualifiers") else "verified"
    return card,data


class Policy(unittest.TestCase):
    def setUp(self):
        self.card,self.review = synthetic()
        self.day = "2026-03-01"
        self.true = dict(u=True,x=False)

    def assess(self, facts=None, day=None):
        return g.decide(self.card,[self.review],{g.fingerprint(self.review)},day or self.day,
                        self.true if facts is None else facts)

    def test_actual_policy_has_no_fabricated_approvals(self):
        self.assertFalse(g.ISSUED_REVIEWS)
        self.assertFalse(g.TRUSTED_REVIEWS)
        self.assertEqual(g.decide(self.card,[self.review],set(),self.day,self.true),"review_missing")

    def test_authorized_fixture_and_any(self):
        self.assertEqual(self.assess(),"supported")
        self.assertEqual(self.assess(dict(u=False,v=True,x=False)),"supported")
        self.assertEqual(self.assess(dict(u=False,v=False,x=False)),"rule_not_established")
        self.assertEqual(self.assess(dict(u=False,x=False)),"facts_missing")
        self.assertEqual(self.assess({}),"facts_missing")

    def test_all(self):
        self.card,self.review=synthetic("all")
        self.assertEqual(self.assess(),"facts_missing")
        self.assertEqual(self.assess(dict(u=True,v=False,x=False)),"rule_not_established")
        self.assertEqual(self.assess(dict(u=True,v=True,x=False)),"supported")

    def test_exception_unknown_cannot_pass(self):
        self.assertEqual(self.assess(dict(u=True,x=True)),"rule_not_established")
        self.assertEqual(self.assess(dict(u=True,x=None)),"facts_missing")
        self.assertEqual(self.assess(dict(u=True)),"facts_missing")

    def test_truth_values_are_typed(self):
        for x in [dict(u=1,x=False),dict(u="yes",x=False),dict(z=True),{"u":True,"x":False,"a":True}]:
            self.assertEqual(self.assess(x),"verification_failed")

    def test_reviewed_version_interval(self):
        self.assertEqual(self.assess(day="2026-01-01"),"supported")
        for d in ["2025-12-31","2027-01-01","tomorrow"]:
            self.assertEqual(self.assess(day=d),"verification_failed")

    def test_subject_and_modal_changes_invalidate(self):
        for field, value in [("modality","may"),("actors",[[0,1,"乙"]]),("conditions",[]),("logic","all")]:
            self.card,self.review=synthetic()
            self.card["event"][field]=value
            self.assertEqual(self.assess(),"verification_failed")

    def test_unresolved_fields(self):
        for k in g.ROLES:
            self.card,self.review=synthetic()
            self.review["fields"][k]="unreviewed"
            self.assertEqual(self.assess(),"verification_failed")
        self.review["fields"].pop("actors")
        self.assertEqual(self.assess(),"verification_failed")

    def test_stale_or_unapproved(self):
        for k, v in [("review_status","pending"),("claim_sha256","stale"),("reviewer",""),("version_basis",None)]:
            self.card,self.review=synthetic()
            self.review[k]=v
            self.assertEqual(self.assess(),"verification_failed")

    def test_block_conflict(self):
        r = dict(self.review,reviewer="TEST_2",review_status="rejected")
        self.assertEqual(g.decide(self.card,[self.review,r],set(map(g.fingerprint,[r,self.review])),
                                  self.day,self.true),"conflicting_reviews")

    def test_unsafe_even_if_marked_approved(self):
        for name, v in [("issues",["operator_conflict"]),("held",["unanchored"]),("threshold",{"operator":"lte"}),
                        ("upstream_reasons",["unresolved"]),("qualifiers",["不少于６０小时"])]:
            self.card,self.review=synthetic()
            self.card[name]=v
            self.review["claim_sha256"]=g.fingerprint(self.card)
            self.assertEqual(self.assess(),"verification_failed")

    def test_unknown_logical_form(self):
        self.card["event"]["logic"]="unknown"
        self.review["claim_sha256"]=g.fingerprint(self.card)
        self.assertEqual(self.assess(),"verification_failed")

    def test_choice_cannot_be_flattened_to_separate_obligations(self):
        for text in ("甲或者乙","控制或者减少","任选其一","至少","通常","方可"):
            self.card,self.review=synthetic()
            self.card["qualifiers"]=[text]
            self.review["fields"]["qualifiers"]="verified"
            self.review["claim_sha256"]=g.fingerprint(self.card)
            self.assertEqual(self.assess(),"verification_failed")


class Store(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sg.readonly()
        cls.addClassCleanup(cls.db.close)
        cls.view = g.load(cls.db)
        cls.graph = read(cp.GRAPH)

    def reject(self, graph):
        with self.assertRaises((sg.Invalid,KeyError)):
            g.Preview(self.db,graph,verify_files=False)

    def test_worksheet(self):
        work = g.worksheet(self.view)
        self.assertEqual(work,read(g.QUEUE))
        self.assertEqual(work["candidate_count"],80)
        self.assertTrue(all(set(c["fields"].values())=={"unreviewed"} for c in work["cards"]))

    def test_no_promotion(self):
        for card in self.view.cards.values():
            self.assertEqual(g.decide(card,[dict(g.checklist(card),review_status="approved")],
                                      g.TRUSTED_REVIEWS,"2026-01-01",{}),"review_missing")

    def test_source_only(self):
        c = next(iter(self.view.cards.values()))
        e = c["event"]
        a = g.answer(self.view,c["source"]["unit_id"],e["kind"],e["focus"],"actors")
        self.assertEqual(a["status"],"source_only")
        self.assertIsNone(a["values"])
        self.assertEqual(a["citation"]["file_sha256"], c["source"]["file_sha256"])
        self.assertEqual(g.answer(self.view,"invalid",e["kind"],e["focus"],"times")["status"],"missing")

    def test_missing_and_corrupt_evidence(self):
        for key in ("unit_id","body_sha256","span"):
            data = deepcopy(self.graph)
            x = next(iter(data["spans"].values()))
            x[key]="corrupted"
            self.reject(data)

    def test_typed_edge_rejects_wrong_end(self):
        for k, value in [("rel","USES_MATERIAL"),("dst","invalid"),("evidence",[]),("review_status","approved")]:
            data = deepcopy(self.graph)
            link = next(e for e in data["edges"].values() if e["rel"]=="RESPONSIBLE")
            link[k]=value
            self.reject(data)

    def test_unbound_action(self):
        data = deepcopy(self.graph)
        e = next(k for k,v in data["edges"].items() if v["rel"]=="STATES")
        del data["edges"][e]
        self.reject(data)

    def test_missing_member_and_wrong_connector(self):
        data = deepcopy(self.graph)
        e = next(k for k,v in data["edges"].items() if v["rel"]=="REQUIRES_CONDITION" and len(v["evidence"])==3)
        del data["edges"][e]
        self.reject(data)
        data = deepcopy(self.graph)
        key = data["changes"][0]["requirement"]
        data["nodes"][key]["logic"]="all"
        self.reject(data)

    def test_numeric_risks_and_multiple_times(self):
        issues = g.worksheet(self.view)["issues"]
        self.assertEqual(issues["operator_conflict"],1)
        self.assertEqual(issues["unmodeled_threshold"],3)
        self.assertEqual(issues["time_scope_review"],1)
        self.assertEqual(issues["unmodeled_choice"],5)
        self.assertEqual(issues["qualified_scope"],4)
        times, = [v["event"]["times"] for v in self.view.cards.values() if len(v["event"]["times"])>1]
        self.assertEqual({x[2] for x in times},{"在受聘期间","每年"})

    def test_quarantine_coverage(self):
        self.assertEqual(sum(len(x["held"]) for x in self.view.cards.values()),12)
        for card in self.view.cards.values():
            self.assertTrue(all(x[0]>=0 for field in ox.FIELDS for x in card["event"][field]))


if __name__=="__main__":
    unittest.main()
