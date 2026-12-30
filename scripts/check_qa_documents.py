"""Release audit. Replays archived observations and verifies negative controls without network access."""

from copy import deepcopy
import unittest

from qa_eval import document_audit as audit, document_report as report
from qa_eval.protocol import load


class PublicationReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = audit.fixed_cases()
        cls.sessions, _ = audit.read("release")
        cls.rows = load(audit.ROOT / "articles.json")

    def test_complete_pair_with_separate_transfer_and_unchanged_previous_rubric(self):
        summary = report.replay()
        result = summary["groups"]
        self.assertEqual(result["before"]["sessions"], [18, 59])
        self.assertEqual(result["release"]["sessions"], [59, 59])
        self.assertEqual(result["release-probe"]["sessions"], [24, 24])
        self.assertEqual(summary["regression"]["regressions"], [])
        self.assertEqual(summary["regression"]["improved"], ["S10"])

    def test_equal_wording_does_not_authorize_a_different_publication(self):
        old, _ = audit.read("before")
        self.assertFalse(report.complete(self.cases["S10"], 0, old["S10"][0], self.rows))
        wrong = self.sessions["V02"][1]
        self.assertFalse(report.complete(self.cases["V01"], 1, wrong, self.rows))

    def test_partial_excerpt_does_not_satisfy_full_original(self):
        turn = deepcopy(self.sessions["T07"][0])
        turn["citations"][0]["focus"] = turn["citations"][0]["focus"][:-1]
        turn["citations"][0]["end"] -= 1
        self.assertFalse(report.complete(self.cases["T07"], 0, turn, self.rows))

    def test_graph_relation_and_endpoints_required(self):
        turn = deepcopy(self.sessions["G04"][0])
        turn["paths"][0][0]["relation"] = "OTHER"
        self.assertFalse(report.complete(self.cases["G04"], 0, turn, self.rows))
        turn["paths"][0][0]["spans"][0][-1] = "不支持的引用"
        with self.assertRaises(ValueError):
            audit.audit_citations({"route": [turn]}, self.rows)

    def test_historical_source_and_business_witness_are_rechecked(self):
        seq = deepcopy(self.sessions["B06"])
        seq[-1]["citations"][0]["doc_version_id"] = "other"
        with self.assertRaises(ValueError):
            audit.audit_citations({"changed": seq}, self.rows)
        seq = deepcopy(self.sessions["B06"])
        seq[1]["clarification"]["proofs"][0]["body"] = "wrong"
        with self.assertRaises(ValueError):
            audit.audit_citations({"changed": seq}, self.rows)

    def test_version_prompt_must_not_reveal_an_unconfirmed_answer(self):
        copied = deepcopy(self.sessions["V01"][0])
        copied["citations"] = self.sessions["V01"][1]["citations"]
        self.assertFalse(report.complete(self.cases["V01"], 0, copied, self.rows))


if __name__ == "__main__":
    unittest.main()
