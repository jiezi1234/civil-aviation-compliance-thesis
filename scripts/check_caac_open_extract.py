"""Regression tests for source-bound open extraction including stale and malformed data."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from unittest.mock import patch
import unittest

import caac_open_pilot as p
import caac_open_eval as ev
import caac_open_run as run
from caac_open_pilot import ox, sg, pack, read


def make(text, actions=(), terms=()):
    row = dict(unit_id="v:u", doc_version_id="v", file_sha256="1"*64,
               body_sha256=sg.digest(text), body_text=text)
    return ox.prepare(row, actions, terms)


def request(**kw):
    return dict(dict(action=1, **{field: [] for field in ox.FIELDS}, modal=None, logic="unknown"), **kw)


def parse(packet, *events, skip=()):
    return ox.decode(packet, pack(dict(events=events, skip=skip)), ox.request_id(packet))


class DataTests(unittest.TestCase):
    def setUp(self):
        self.text = "甲应当报送材料。乙应当保存材料。"
        self.packet = make(self.text, [("要求", [3, 5, "报送"], "normalized")], [([5, 7, "材料"], "inventory")])

    def test_any_original_occurrence(self):
        p = self.packet
        self.assertEqual(len(p["terms"]), 2)
        self.assertEqual(ox.choose(p, ["材料", 2]), [13, 15, "材料"])
        self.assertEqual(ox.choose(p, 1), [5, 7, "材料"])
        self.assertEqual(ox.choose(p, "乙"), [8, 9, "乙"])
        self.assertEqual(ox.literal("甲甲甲", ["甲甲", 2]), [1, 3, "甲甲"])

    def test_bad_selectors(self):
        for x in [True, 0, -1, 3, "材料", ["材料", False], ["材料", 0], ["材料", 3], ["", 1], "上下文", {}, None]:
            with self.assertRaises(sg.Invalid):
                ox.choose(self.packet, x)

    def test_unlisted_action(self):
        r = parse(self.packet, request(action=["要求", "保存"], actors=["乙"], materials=[2]), skip=[1])
        self.assertTrue(r["accounted"])
        self.assertEqual(r["events"][0]["focus"], [11, 13, "保存"])
        self.assertEqual(r["events"][0]["actors"], [[8, 9, "乙"]])
        self.assertEqual(r["events"][0]["review_status"], "pending")

    def test_no_actions_is_not_a_dead_end(self):
        p0 = make(self.text)
        r = parse(p0, request(action=["要求", "报送"], actors=["甲"]))
        self.assertTrue(r["accounted"])
        self.assertEqual(len(r["events"]), 1)

    def test_bad_field_preserves_other_fields(self):
        r = parse(self.packet, request(actors=["甲"], materials=["材料"], modal="无"))
        self.assertEqual(len(r["events"][0]["issues"]), 2)
        self.assertEqual(r["events"][0]["actors"], [[0, 1, "甲"]])
        self.assertFalse(r["events"][0]["materials"])

    def test_unknown_action_isolated(self):
        x = parse(self.packet, request(action=True), request())
        self.assertEqual(len(x["events"]), 1)
        self.assertEqual(len(x["rejected"]), 1)

    def test_invalid_response_control(self):
        p0 = self.packet
        for text in ['{"events":[],"skip":[],"skip":[]}', '{}', '{"events":[],"skip":[true]}']:
            with self.assertRaises(sg.Invalid):
                ox.decode(p0, text, ox.request_id(p0))
        for finish in ("length", "filtered"):
            with self.assertRaises(sg.Invalid):
                ox.decode(p0, "{}", ox.request_id(p0), finish)

    def test_duplicates_and_skips(self):
        self.assertFalse(parse(self.packet, request(), skip=[1])["accounted"])
        self.assertFalse(parse(self.packet)["accounted"])
        self.assertTrue(parse(self.packet, skip=[1])["accounted"])
        self.assertEqual(parse(self.packet, request(), request())["rejected"][0]["reason"], "duplicate_action")
        r = parse(self.packet, request(actors=["报送"], materials=[1, 1]))
        self.assertEqual(len(r["events"][0]["issues"]), 2)

    def test_invalidation(self):
        for field in ("unit_id", "body_sha256", "doc_version_id", "file_sha256"):
            other = deepcopy(self.packet)
            other["source"][field] += "!"
            with self.assertRaises(sg.Invalid):
                ox.decode(other, "{}", ox.request_id(self.packet))
        p2 = deepcopy(self.packet)
        p2["actions"][0]["focus"] = [11, 13, "保存"]
        with self.assertRaises(sg.Invalid):
            ox.decode(p2, "{}", ox.request_id(self.packet))

    def test_group_boundary(self):
        seq = list(ox.lists("有下列情形之一的：（一）甲；（二）乙。（三）丙。"))
        self.assertEqual([x[2] for x in seq[0]["members"]], ["甲", "乙", "丙"])
        self.assertEqual(seq[0]["logic_hint"], "any")
        self.assertEqual(list(ox.lists("同时具备下列条件：(a)甲;(b)乙."))[0]["logic_hint"], "all")
        self.assertEqual(list(ox.lists("条件之一：(1)甲;(3)乙."))[0]["logic_hint"], "unknown")
        self.assertEqual(list(ox.lists("（一）甲。另有义务。（二）乙。"))[0]["issues"], ["multiple_sentences"])

    def test_titles_preserved(self):
        p0 = make("提交下列材料：（一）《甲和乙》以及授权书；（二）证明材料。")
        terms = {v["span"][2] for v in p0["terms"]}
        self.assertIn("《甲和乙》", terms)
        self.assertNotIn("《甲", terms)
        self.assertIn("《甲和乙》以及授权书", terms)

    def test_no_weakening_comparison(self):
        p0 = make("飞行时间不少于60小时。")
        self.assertEqual([a["focus"][2] for a in p0["actions"]], ["不少于"])


class FrozenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.batches = read(p.INPUT)
        cls.drafts = read(p.DRAFT)

    def test_rebuild_with_no_labels_or_role_responses(self):
        def limited(path):
            if path.name not in ("动作记录.json", "动作证据.json", p.PANEL.name):
                raise AssertionError(path)
            return read(path)
        with closing(sg.readonly()) as db, patch.object(p, "read", side_effect=limited):
            inputs, inv = p.build_inputs(db)
        self.assertEqual(inputs, self.batches)
        self.assertEqual(p.replay(inputs, inv), self.drafts)

    def test_no_identifier_or_grade_in_model_payload(self):
        for sid, x in self.batches["samples"].items():
            payload = ox.messages(x["packet"])
            data = p.json.loads(payload[-1]["content"])
            self.assertEqual(set(data), {"text", "actions", "terms"})
            self.assertNotIn(sid, payload[-1]["content"])

    def test_registered_fingerprints(self):
        self.assertEqual(run.manifest(run.jobs()), read(run.LOCK))

    def test_no_silent_role_transfer(self):
        held = [x for d in self.drafts["samples"].values() for x in d["held"] if x["reason"] == "action_changed"]
        self.assertEqual(len(held), 19)
        linked = [v for d in self.drafts["samples"].values() for c in d["claims"] for v in c["links"]
                  if v["channel"] == "legacy"]
        self.assertEqual(len(linked) + len(held), 253)
        self.assertTrue(all(not d["trusted"] for d in self.drafts["samples"].values()))

    def test_scoring(self):
        report = read(ev.REPORT)
        live = ev.score_batches(self.batches, self.drafts, read(p.direct.v.LABELS))
        for key, result in live.items():
            self.assertEqual(pack(result), pack(report[key]))
        self.assertEqual(live["changes"], dict(gained=84, kept=129, still_missing=15))
        self.assertEqual(live["hypotheses"]["agreement"]["relation"]["fp"], 8)

    def test_first_class_list_and_repeated_terms(self):
        s = self.batches["samples"]
        self.assertEqual(len(s["Q13"]["packet"]["lists"][0]["members"]), 6)
        self.assertEqual(len(s["Q11"]["packet"]["lists"][0]["members"]), 4)
        self.assertFalse(s["Q14"]["old_actions"])
        self.assertTrue(s["Q14"]["packet"]["actions"])


if __name__ == "__main__":
    unittest.main()
