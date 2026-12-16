"""Offline tests for the two archived examples and routing edge cases."""
from copy import deepcopy
import json
import unittest

import caac_quality_pilot as pilot


class QualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queue = pilot.prepare()
        cls.cards = {c["fact"]["focus"]: c for c in cls.queue["cards"]}
        report = json.loads((pilot.graph.OUT / "事实映射与校验.json").read_bytes())
        cls.entries = {e["original"]["focus"]: e for e in report["lineage"]}

    def test_all_pending(self):
        self.assertEqual(len(self.cards), 5)
        self.assertTrue(all(c["review_status"] == "pending" for c in self.cards.values()))
        self.assertEqual(self.queue["counts"], {"sample_pool": 1, "model_review": 1, "human_review": 3})
        self.assertEqual(self.queue["proposed_review_jobs"], ["J00010"])

    def test_issues_are_local(self):
        self.assertEqual(self.cards["报送"]["reasons"], [])
        self.assertEqual(self.cards["上传"]["reasons"], ["modal_scope"])
        self.assertEqual(self.cards["报送"]["corrections"][0]["rule"], "system_channel")
        self.assertEqual(self.cards["说明"]["corrections"][0]["rule"], "contiguous_condition")
        self.assertEqual(self.cards["上传"]["corrections"], [])

    def test_one_review_budget(self):
        self.assertEqual(self.cards["上传"]["next_action"], "human_review")
        self.assertEqual(self.cards["作出许可决定"]["next_action"], "model_review")
        entry = self.entries["作出许可决定"]
        self.assertEqual(pilot.classify(entry, [], True)[0], "human_review")
        self.assertEqual(pilot.classify(self.entries["报送"], ["check_time_scope"], False)[0], "model_review")

    def test_reject_bad_history(self):
        r = json.loads((pilot.graph.INPUT / "D21-v0.2.json").read_bytes())
        bad = deepcopy(r)
        bad["rounds"][-1]["usage"]["finish"] = "length"
        with self.assertRaises(ValueError):
            pilot.history(bad)
        r["rounds"].append(r["rounds"][-1])
        with self.assertRaises(ValueError):
            pilot.history(r)

    def test_context_cannot_create_actor(self):
        lead, = self.cards["填写"]["context_leads"]
        self.assertIn("现场确认人员应当填写", lead["quote"])
        self.assertEqual(lead["role"], "context_only")
        self.assertNotEqual(lead["unit_id"], self.cards["填写"]["evidence"]["unit_id"])
        self.assertFalse(self.cards["说明"]["context_leads"])
        for action in ["说明", "填写"]:
            card = self.cards[action]
            self.assertEqual(card["fact"]["actors"], [])
            self.assertEqual(card["next_action"], "human_review")

    def test_unknown_or_unmapped_does_not_pass(self):
        item = self.entries["报送"]
        self.assertEqual(pilot.classify(item, ["other_issue"], False)[0], "human_review")
        self.assertEqual(pilot.classify({"fact":item["original"]}, [], False),
                         ("human_review", ["unmapped"]))
        tr = dict(index=0, source_issues=["1:uncertain", "schema_warning"])
        self.assertEqual(pilot.local_issues(tr, [{}, {}]), ["schema_warning"])
        with self.assertRaises(ValueError):
            pilot.local_issues(tr, [{}])

    def test_worksheet_groups_articles(self):
        page = pilot.worksheet(self.queue).decode()
        self.assertEqual(page.count("\n## "), 2)
        self.assertEqual(page.count("\n### "), 5)
        for c in self.cards.values():
            self.assertIn(c["evidence"]["quote"], page)

    def test_deterministic(self):
        self.assertEqual(pilot.prepare(), self.queue)


if __name__ == "__main__":
    unittest.main()
