"""Integrity and scoring checks for the missing-condition study. All tests run offline."""

from copy import deepcopy
import unittest

from qa_eval import condition_audit as audit
from qa_eval import condition_report as report
from qa_eval.protocol import fingerprint, load


class ConditionStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = audit.definitions()
        cls.runs, cls.ledger = audit.read_all()
        cls.rows, cls.pages = audit.sources(cls.cases, cls.runs)
        cls.reviews = load(audit.ROOT / "review.json")
        cls.metrics = load(audit.ROOT / "metrics.json")

    def test_replay_is_reproducible_without_running_the_agent(self):
        self.assertEqual(report.replay(), self.metrics)
        self.assertEqual(self.metrics["history_count"], 1072 + 64 + 207)
        self.assertEqual(self.metrics["baseline"], dict(n=14, first=2, second=5, both=1, standalone=13))
        self.assertEqual(sum(b["sessions"] for b in self.ledger if b["arm"] == "live"), 145 + 24)
        self.assertEqual(sum(b["sessions"] for b in self.ledger if b["arm"] == "patch"), 161)
        self.assertEqual(set(self.metrics["isolation"]), {"transfer", "fresh", "holdout", "confirmation"})

    def test_unseen_and_repeated_sessions_stay_separate(self):
        results = self.metrics["comparisons"]
        self.assertEqual([results[arm]["B"]["both"] for arm in ("before", "live", "patch")], [1, 0, 6])
        self.assertEqual(results["patch"]["B"]["failures"], ["B04", "B06"])
        self.assertNotIn("T", results["patch"])
        for letters, sessions, expected, asks in [
            ("CXHWB", 46, 44, 44),
            ("FKIYE", 46, 44, 0),
            ("OJZV", 32, 29, 0),
        ]:
            group = [results["patch"][s] for s in letters]
            self.assertEqual(
                [sum(m[f] for m in group) for f in ("n", "both", "asked")], [sessions, expected, asks]
            )

    def test_readable_report_keeps_all_failures_first(self):
        guide = (audit.ROOT / "逐题核对.md").read_text(encoding="utf8")
        start, completed = guide.split("## 定版补测题的通过项")
        for k in ("B04", "B06", "E04", "E06", "S10", "V01", "V04", "V06"):
            self.assertIn("### " + k + "　未通过", start)
        self.assertEqual(completed.count("### "), 44)
        self.assertIn(self.runs["patch"]["B05"][0]["answer"], completed)

    def test_trial_driver_receives_no_solution(self):
        for part in audit.MAIN + ("challenge", "holdout", "confirmation", "conversations", "singles"):
            for item in audit.sequence(part):
                self.assertEqual(set(item), {"key", "messages"})
                self.assertTrue(all(isinstance(s, str) and s for s in item["messages"]))
                if item["key"][0] in "HXWB":
                    r = self.cases[audit.code_for(item["key"])]
                    self.assertEqual(item["messages"], [r["question"], r["statement"]])

    def test_rejects_a_different_runtime_or_prompt(self):
        items = audit.sequence("confirmation")
        block = audit.parse((audit.ROOT / "live-confirmation.jsonl").read_text("utf8"))[0]
        with self.assertRaises(ValueError):
            audit.verify_plan("before", "confirmation", block, items)
        with self.assertRaises(ValueError):
            audit.verify_plan("live", "confirmation", block, items[:-1])

    def test_first_round_is_not_graded_on_status_alone(self):
        sample = self.runs["stable"]["W05"][0]
        auto = report.evaluate(self.cases["W05"], "W05", 1, sample, self.rows)
        self.assertTrue(auto["automation"])
        self.assertFalse(self.reviews["stable"]["W05"][0]["accept"])
        self.assertEqual(self.metrics["comparisons"]["stable"]["W"]["asked"], 5)
        self.assertEqual(self.metrics["comparisons"]["stable"]["W"]["first"], 4)

    def test_unrelated_session_cannot_inherit_a_pass(self):
        case = self.cases["C03"]
        first = self.runs["live"]["C03"][0]
        note = self.reviews["live"]["C07"][0]
        with self.assertRaisesRegex(ValueError, "assessment"):
            report.record(case, "C03", 1, first, self.rows, note)

    def test_same_text_in_an_amending_decision_does_not_pass(self):
        sample = self.runs["live"]["S10"][0]
        note = dict(accept=True, reason="same phrase", digest=fingerprint(sample))
        with self.assertRaisesRegex(ValueError, "missing evidence"):
            report.record(self.cases["C10"], "S10", 1, sample, self.rows, note)

    def test_proofs_must_come_from_the_read_version_and_valid_spans(self):
        src = self.runs["live"]["C07"][0]
        for field in ("version", "body", "span", "read"):
            sample = deepcopy(src)
            p = sample["clarification"]
            if field == "version":
                p["version"] = "unread-version"
            elif field == "body":
                p["proofs"][0]["body"] = "0" * 64
            elif field == "span":
                p["proofs"][0]["when"] = [-3, 2]
            else:
                sample["retrieval"]["read"] = []
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit.audit_proof(sample, self.rows)

    def test_reminders_cannot_introduce_new_choices(self):
        first, again = self.runs["stable"]["W07"]
        audit.audit_proof(again, self.rows, first)
        edited = deepcopy(again)
        edited["clarification"]["options"][0] = "changed"
        with self.assertRaisesRegex(ValueError, "Unbound"):
            audit.audit_proof(edited, self.rows, first)
        self.assertFalse(self.reviews["stable"]["W07"][1]["accept"])

    def test_answer_coverage_without_context_is_not_a_completed_conversation(self):
        src = self.runs["live"]["W02"]
        scores = [dict(passed=True, excerpts=0, action="new"), dict(passed=True, excerpts=1, action="new")]
        result = report.summarize({"W02": scores}, {"W02": src})["W"]
        self.assertEqual((result["first"], result["covered"], result["linked"], result["both"]), (1, 1, 0, 0))

    def test_confirmation_cannot_change_previous_judgments(self):
        changed = deepcopy(self.reviews)
        changed["stable"]["W05"][0]["accept"] = True
        with self.assertRaisesRegex(ValueError, "Earlier review"):
            audit.check_first_runs(self.cases, self.runs, changed, self.rows)

    def test_noncontinuous_originals_have_reviewed_offsets(self):
        notes = audit.page_notes(self.rows, self.pages)
        self.assertEqual(notes["reviewed"], sum(r["body_match"] != "normalized" for r in self.pages.values()))
        self.assertEqual(self.metrics["visual"], notes)


if __name__ == "__main__":
    unittest.main()
