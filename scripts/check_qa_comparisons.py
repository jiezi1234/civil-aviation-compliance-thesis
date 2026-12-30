"""Replay the comparison study, including controls against optimistic scoring."""

from copy import deepcopy
import unittest

from qa_eval import comparison_audit as audit, comparison_report as report, comparison_score as score
from qa_eval.protocol import load


class ComparisonAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs, cls.meta = audit.read_all(False)
        cls.cases = {c["key"]: c for c in audit.spec("cases")["cases"]}
        cls.rows = load(audit.REPORT / "articles.json")
        cls.order = load(audit.REPORT / "placement.json")["overrides"]

    def test_replay_and_limits(self):
        result = report.replay()
        metrics = result["results"]
        self.assertEqual(metrics["before-focus"]["passed"], 59)
        self.assertEqual(metrics["active-focus"]["passed"], 66)
        self.assertEqual(metrics["active-focus"]["alignment_failed"], [])
        self.assertEqual(metrics["hold-probe"]["passed"], 28)
        self.assertEqual(metrics["final-probe"]["alignment_failed"], ["P19"])
        self.assertEqual(metrics["extra-challenge"]["passed"], 18)
        self.assertEqual(metrics["final-repeat"]["passed"], 15)
        self.assertEqual(metrics["active-free"]["passed"], 10)
        self.assertEqual(metrics["active-free"]["statuses"].get("clarify"), 2)
        self.assertEqual(metrics["active-follow"]["resumed"], ["F10", "F11"])
        self.assertEqual(metrics["active-choice"]["resumed"], ["F10"])
        regression = result["regression"]["final"]
        self.assertEqual(regression["gains"], ["V01"])
        self.assertEqual(regression["losses"], [])
        self.assertEqual(regression["documents"]["sessions"], [59, 59])
        self.assertEqual(regression["editions"]["sessions"], [24, 24])
        self.assertEqual(set(regression["remaining"].values()), {"ambiguous_version"})

    def test_swapped_same_citation_rejected(self):
        t = deepcopy(self.runs["active-focus"]["A01"][0])
        items = t["breakdown"]["items"]
        items[0]["evidence"], items[1]["evidence"] = items[1]["evidence"], items[0]["evidence"]
        case = self.cases["A01"]
        with self.assertRaises(ValueError):
            audit.audit_order(t, case["messages"])
        # Even swapping the displayed excerpts along with the offsets is wrong.
        self.assertFalse(report.placement(case, [t], self.order))

    def test_moving_item_to_common_does_not_satisfy_direct_check(self):
        t = deepcopy(self.runs["active-focus"]["V01"][0])
        b = t["breakdown"]
        arm = b["items"][0]
        b["common"] = arm["evidence"]
        arm["evidence"] = []
        b["gaps"] = [arm["label"]]
        b["complete"] = False
        t["status"] = "partial"
        t["unanswered"] = arm["label"]
        self.assertFalse(report.placement(self.cases["V01"], [t], self.order))

    def test_lost_extra_condition_is_a_failure(self):
        t = deepcopy(self.runs["active-focus"]["M03"][0])
        del t["unanswered"]
        rec = score.assess(self.cases["M03"], [t], self.rows)
        self.assertFalse(rec["passed"])
        self.assertIn("未逐项说明缺口", rec["issues"])
        with self.assertRaises(ValueError):
            audit.audit_order(t, self.cases["M03"]["messages"])

    def test_duplicate_basis_does_not_inflate_the_count(self):
        self.assertFalse(score._distinct([["甲"], ["乙"]], ["甲乙"]))
        self.assertTrue(score._distinct([["甲"], ["乙"]], ["甲", "乙"]))

    def test_offset_outside_article_and_replacement_version(self):
        t = deepcopy(self.runs["active-focus"]["V01"][0])
        t["breakdown"]["items"][1]["evidence"][0]["end"] += 1
        with self.assertRaises(ValueError):
            audit.audit_order(t, self.cases["V01"]["messages"])
        t["citations"][0]["doc_version_id"] = "another"
        with self.assertRaises(ValueError):
            audit.document_audit.audit_citations({"V01": [t]}, self.rows)

    def test_multiple_questions_do_not_hide_first_turn_failure(self):
        t = deepcopy(self.runs["active-focus"]["V04"])
        t[0]["decision"]["reason"] = "missing_scope"
        result = score.assess(self.cases["V04"], t, self.rows)
        self.assertFalse(result["passed"])
        self.assertIn("首轮未满足预期", result["issues"])

    def test_document_choice_keeps_one_source(self):
        first, last = self.runs["active-choice"]["F10"]
        self.assertFalse(first["citations"])
        self.assertEqual(len(first["clarification"]["options"]), 2)
        self.assertEqual(
            {c["title"] for c in last["citations"]}, {first["clarification"]["options"][0][1:-1]}
        )
        self.assertEqual(
            [i["label"] for i in last["breakdown"]["items"]], ["日常防范", "动物已在飞行区内逃逸"]
        )


if __name__ == "__main__":
    unittest.main()
