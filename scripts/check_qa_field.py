"""Round 19. Replay the sealed records offline without changing service state or contacting a model."""

from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime
from io import StringIO
import re
import unittest

import caac_holdout as ho
from qa_eval import field_data as data
from qa_eval import field_metrics as metrics
from qa_eval import field_replay
from qa_eval import field_score as scoring
from qa_eval.field_protocol import ARMS, MAIN, ORDER, REPORT
from qa_eval.paired_data import parse
from qa_eval.paired_lock import clean
from qa_eval.protocol import fingerprint, load, sha


class FieldStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg, cls.lock, cls.plan, cls.parts = data.protocol()
        _, cls.runs, cls.times = data.read_runs()
        cls.rows = load(REPORT / "articles.json")
        cls.scores = load(REPORT / "grades.json")
        cls.stats = load(REPORT / "report.json")["stats"]
        cls.main = [k for k in cls.plan if k[0] in MAIN]

    def test_registration_bound_to_runs(self):
        self.assertEqual([(p["arm"], p["part"]) for p in self.times], ORDER)
        self.assertEqual(len(self.times), 22)
        self.assertEqual(len(self.main), 120)
        self.assertEqual(sum(len(self.plan[k]) for k in self.main), 232)
        self.assertEqual(sum(map(len, self.plan.values())), 342)
        self.assertEqual(len(self.plan), 184)
        for tasks in self.parts.values():
            for t in tasks:
                self.assertEqual(set(t), {"key", "messages"})
                self.assertEqual(t["messages"], [x["message"] for x in self.plan[t["key"]]])
        self.assertLess(
            datetime.fromisoformat(self.lock["registered"]), datetime.fromisoformat(self.times[0]["started"])
        )

    def test_main_no_explicit_locator_or_reused_reference(self):
        labels = {clean(r["title"]) for r in self.rows.values()} - {""}
        owners = {}
        for k in self.main:
            for t in self.plan[k]:
                self.assertNotRegex(
                    t["message"], re.compile(r"《|》|第[\d.一二三四五六七八九十百零〇]+条|CCAR|AP-", re.I)
                )
                self.assertFalse(any(x in clean(t["message"]) for x in labels))
                for g in t["goal"]:
                    for u in g["accepted"]:
                        self.assertEqual(owners.setdefault(u, k), k)
                        self.assertEqual(
                            ho.article(self.rows[u]["body_text"]),
                            ho.article(self.rows[g["unit"]]["body_text"]),
                        )
        self.assertEqual(len(owners), 160)
        self.assertEqual(len({ho.family(self.rows[u]["title"]) for u in owners}), 36)

    def test_matched_controls_and_repeats(self):
        for k, ts in self.plan.items():
            if k.startswith("I"):
                self.assertEqual(self.plan["B" + k[1:]], [t for t in ts if t["kind"] != "social"])
                self.assertIn(len(ts), (3, 4))
            if k.startswith("C"):
                substitute = self.plan["S" + k[1:]][0]
                self.assertNotEqual(ts[-1]["message"], substitute["message"])
                self.assertEqual(substitute, ts[-1] | {"message": substitute["message"]})
            if k.startswith("R"):
                self.assertEqual(self.plan[k[1:]], ts)

    def test_tampered_block_rejected(self):
        tasks = self.parts["main1"]
        raw = parse((REPORT / "before.jsonl").read_text("utf8"))[: len(tasks) + 2]

        def validate(entries):
            return data.check_block(
                entries, "before", "main1", tasks, self.cfg, datetime.fromisoformat(self.lock["registered"])
            )

        self.assertEqual(len(validate(raw)[0]), 20)
        for i, key, value in ((0, "arm", "after"), (1, "request_sha256", "changed"), (-1, "calls", 0)):
            fake = list(raw)
            fake[i] = raw[i] | {key: value}
            with self.assertRaises(ValueError):
                validate(fake)
        with self.assertRaises(ValueError):
            validate([raw[0], raw[2], raw[1], *raw[3:]])
        with self.assertRaises(ValueError):
            parse('{"session_id":"example"}')

    def test_aliases_do_not_shift_rank_or_double_count(self):
        goals = [{"unit": "A", "accepted": ["A", "a"]}, {"unit": "B", "accepted": ["B"]}]
        result = scoring.ranks(goals, ["a", "A", "X", "Y", "Z", "B"])
        self.assertEqual(result["ranks"], [1, 6])
        self.assertFalse(result["full5"])
        self.assertTrue(result["full20"])
        self.assertEqual(result["recall5"], 0.5)
        self.assertFalse(scoring.contains(goals, {"a", "A"}))
        self.assertTrue(scoring.contains(goals, {"a", "B"}))

    def test_blind_cards_depend_on_visible_history(self):
        ts = deepcopy(self.runs["after"]["I16"])

        def digest():
            return fingerprint(scoring.card(self.plan["I16"], ts, len(ts) - 1))

        value = digest()
        ts[0].update(ms=99, runtime={})
        self.assertEqual(value, digest())
        ts[0]["answer"] += "?"
        self.assertNotEqual(value, digest())

    def test_correct_annotation_cannot_override_broken_evidence(self):
        e = self.plan["B16"][0]
        clean_turn = self.runs["after"]["B16"][0]

        def judge(t):
            observed = scoring.inspect_turn(e, t, self.rows, [], [e["message"]])
            return scoring.score(t, observed, {"event": "ok", "support": "yes"})

        self.assertTrue(judge(clean_turn)["passed"])
        for key, value in [
            ("history_ok", False),
            ("focus", "x"),
            ("file_sha256", "x"),
            ("doc_version_id", "x"),
        ]:
            t = deepcopy(clean_turn)
            t["citations"][0][key] = value
            result = judge(t)
            self.assertFalse(result["passed"])
            self.assertFalse(result["faithful"])
        t = deepcopy(clean_turn)
        t["retrieval"]["read"] = []
        self.assertFalse(judge(t)["integrity"])

    def test_intent_and_evidence_are_separate(self):
        k = "I16"
        event = self.scores["after"][k][1]
        self.assertTrue(event["gate"])
        self.assertFalse(event["passed"])
        self.assertIsNone(event["faithful"])
        with self.assertRaises(ValueError):
            scoring.score(self.runs["after"][k][1], event, {"event": "ok", "support": "yes"})
        self.assertFalse(metrics.passed([]))
        self.assertFalse(metrics.passed(self.scores["after"][k]))
        self.assertTrue(metrics.passed(self.scores["after"]["B16"]))

    def test_business_denominators_never_include_controls(self):
        contrast = self.stats["paired"]
        self.assertEqual(
            [len(contrast["cells"][x]) for x in ("both", "gain", "loss", "neither")], [50, 1, 12, 57]
        )
        self.assertEqual(contrast["cells"]["gain"], ["C04"])
        self.assertEqual(contrast["delta_pp"], -9.17)
        for arm in ARMS:
            s = self.stats["arms"][arm]
            self.assertEqual(s["primary"]["total"], 120)
            self.assertEqual(s["retrieval"]["read"]["total"], 52)
            self.assertEqual(s["business"]["total"], 180)
            self.assertEqual(s["tasks"]["social"]["total"], 52)
            self.assertEqual(s["clarify"]["valid"]["total"], 20)
            self.assertEqual(s["clarify"]["extra"]["total"], 160)
            self.assertEqual(s["versions"]["ask"]["total"], 6)
            self.assertEqual(s["repeats"]["pairs"]["n"], 16)

    def test_interrupted_followup_is_distinct_from_entire_session(self):
        for arm in ARMS:
            x = self.stats["arms"][arm]["dialogue"]["interruptions"]["all"]
            self.assertEqual(x["after_good_first"]["n"], 16)
            self.assertEqual(x["next_pair"]["n"], 24)
            self.assertEqual(x["social"]["total"], 29)
            self.assertEqual(x["sessions"]["n"], 3)
            for pair in (x["next_pair"], x["after_good_first"]):
                self.assertEqual(pair["cells"]["loss"], ["I16", "I17", "I20", "I21"])
                self.assertEqual(pair["cells"]["gain"], [])
                for k in pair["cells"]["loss"]:
                    ts = self.runs[arm][k]
                    self.assertEqual([t["context"]["refs"] for t in ts], [1, 0, 0])
                    self.assertEqual((ts[1]["status"], ts[2]["action"]), ("outside", "unclear"))
                    self.assertEqual(self.runs[arm]["B" + k[1:]][1]["action"], "followup")

    def test_post_hoc_family_concentration_and_alternative_targets(self):
        # Diagnostic only. Neither exclusion nor the relaxed label changes the registered score.
        def families(k):
            return {ho.family(self.rows[g["unit"]]["title"]) for t in self.plan[k] for g in t["goal"]}

        selected = {"民用航空气象地面观测规范", "民用航空法"}
        other = [k for k in self.main if not selected & families(k)]
        self.assertEqual(len(other), 103)

        def result(keys):
            return [sum(metrics.passed(self.scores[a][k]) for k in keys) for a in ARMS]

        self.assertEqual(result(other), [51, 50])
        self.assertEqual(result([k for k in other if k.startswith("M")]), [6, 5])
        relaxed = [
            sum(all(t["passed"] or t["event"] == "alternative" for t in self.scores[a][k]) for k in self.main)
            for a in ARMS
        ]
        self.assertEqual(relaxed, [63, 52])

    def test_without_short_names_and_without_document_queries(self):
        # Additional, explicitly exploratory restriction on top of the registered main set.
        def eligible(k):
            turns = self.plan[k]
            return (
                not k.startswith("L")
                and any(t["kind"] != "social" for t in turns)
                and not any(re.search(r"民航法|飞行基本规则|20[0-9][0-9]年", t["message"]) for t in turns)
            )

        keys = [k for k in self.main if eligible(k)]
        self.assertEqual(len(keys), 91)
        self.assertEqual([sum(metrics.passed(self.scores[a][k]) for k in keys) for a in ARMS], [41, 35])
        self.assertEqual(sum(k.startswith("N") for k in keys), 23)
        self.assertEqual(sum(metrics.passed(self.scores["after"][k]) for k in keys if k.startswith("N")), 20)

    def test_silent_topic_reset_on_same_subject_or_correction(self):
        # T09 to T12 intentionally switch topics, so do not treat their second message as a reset.
        ts = [self.runs["after"][f"T{i:02}"][1] for i in range(1, 9)]
        self.assertEqual([t["action"] for t in ts], ["new"] * 8)
        self.assertEqual(sum(self.scores["after"][f"T{i:02}"][1]["passed"] for i in range(1, 9)), 1)
        daily_failures = [
            self.runs["after"][k][n]
            for k in self.main
            for n, j in enumerate(self.scores["after"][k])
            if j["kind"] == "social" and not j["passed"]
        ]
        self.assertEqual(len(daily_failures), 26)
        self.assertEqual(sum(t["status"] == "outside" for t in daily_failures), 23)

    def test_post_hoc_edition_checks_are_separate_from_scoring(self):
        import unicodedata

        def body(r):
            compact = re.sub(r"\s+", "", unicodedata.normalize("NFC", r["body_text"]))
            return compact.removeprefix(r["label"])

        appendix = load(REPORT.parent / "19-版本差异补查.json")
        self.assertEqual(
            fingerprint(appendix), "3c171015b7b2368396040e944aa4271f2ecc8f47e9cd89b6711f55c90c45a7bc"
        )
        self.assertEqual(appendix["study"], fingerprint(load(REPORT / "manifest.json")))
        new = {u: e["article"] for u, e in appendix["additional"].items()}
        self.assertEqual(len(new), 4)
        self.assertFalse(new.keys() & self.rows.keys())
        rows = self.rows | new
        for u, r in new.items():
            self.assertEqual(u, r["unit_id"])
            self.assertEqual(sha(r["body_text"]), r["body_sha256"])
        for k, groups in appendix["groups"].items():
            for goal, ids in zip(self.plan[k][-1]["goal"], groups, strict=True):
                self.assertEqual(set(ids) - new.keys(), set(goal["accepted"]))
                self.assertGreater(len({rows[u]["source_id"] for u in ids}), 1)
                self.assertEqual(len({body(rows[u]) for u in ids}) == 1, k in {"L12", "M04", "M05", "N13"})
                if k in {"L12", "M04", "M05"}:
                    self.assertEqual(len({rows[u]["label"] for u in ids}), 2)

    def test_replay_every_artifact_without_network(self):
        capture = StringIO()
        with redirect_stdout(capture):
            field_replay.replay()
        self.assertIn("22 blocks 368 sessions 684 turns", capture.getvalue())
        self.assertIn(fingerprint(load(REPORT / "manifest.json")), capture.getvalue())


if __name__ == "__main__":
    unittest.main()
