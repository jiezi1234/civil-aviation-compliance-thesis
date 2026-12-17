"""Offline regression and counterexamples for evidence linking. No network access."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
import tempfile
import unittest

import caac_batch as batch
import caac_batch_audit as audit
import caac_evidence_links as ev
import caac_fact_guard as guard


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = batch.load_plan()
        cls.records = audit.read("任务记录.json")
        rows, _, _ = guard.build(cls.plan, cls.records)
        cls.rows = {(r["job_id"], r["index"]): r for r in rows}
        cls.jobs = {j["job_id"]: j["targets"][0] for j, _ in cls.plan}
        facts, cls.spans = ev.build(cls.plan, deepcopy(rows))
        cls.facts = {(f["job_id"], f["index"]): f for f in facts}

    def quote(self, key):
        return self.spans[key]["quote"]

    def link(self, job, index, rule):
        links = self.facts[job, index]["links"]
        found = [l for l in links if l["rule"] == rule and l["status"] == "linked"]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_replay(self):
        self.assertEqual(self.rows.keys(), self.facts.keys())
        report = ev.summary(list(self.facts.values()), self.spans)
        self.assertEqual(report["by_status"], dict(direct=92, multi=7, hold=2, quarantine=1))
        self.assertEqual(report["link_status"], dict(linked=17, candidate=4))
        for k, f in self.facts.items():
            self.assertEqual(f["fact"], self.rows[k]["fact"])
            self.assertEqual(f["review_status"], "pending")
            self.assertEqual(f["status"] == "multi",
                             self.rows[k]["route"] == "evidence_hold" and not f["remaining"])
            for support in f["field_support"].values():
                self.assertTrue(set(support["evidence_ids"]) <= set(f["evidence_ids"]))

    def test_every_span_is_a_real_slice(self):
        used = set()
        for f in self.facts.values():
            seg = self.jobs[f["job_id"]]
            for ids in [*f["support_roles"].values(), *f["candidate_roles"].values()]:
                for sid in ids:
                    used.add(sid)
                    span = self.spans[sid]
                    a, b = span["start_offset"], span["end_offset"]
                    self.assertTrue(seg["start"] <= a < b <= seg["end"])
                    self.assertEqual(span["quote"], seg["text"][a-seg["start"]:b-seg["start"]])
                    self.assertEqual((span["unit_id"], span["body_sha256"]),
                                     (seg["unit_id"], seg["body_sha256"]))
        self.assertEqual(used, self.spans.keys())

    def test_system_and_implicit_form_are_shared_but_not_deadline(self):
        for rule, expected in [("system", "中国民用航空安全信息系统"), ("report_form", "民用航空安全信息报告表")]:
            a, b = (self.link("J00033", i, rule) for i in (1, 2))
            self.assertEqual(a["source_id"], b["source_id"])
            self.assertEqual(self.quote(a["source_id"]), expected)
            self.assertEqual(self.quote(a["mention_id"]), "该系统" if rule == "system" else "上报")
            self.assertEqual(self.quote(b["mention_id"]), "该系统" if rule == "system" else "补报")
            self.assertNotEqual(a["mention_id"], b["mention_id"])
        for i in (1, 2):
            f = self.facts["J00033", i]
            self.assertFalse(f["fact"]["actors"])
            self.assertEqual(any("3日" in self.quote(k) for k in f["evidence_ids"]), i == 2)

    def test_retention_actor_only(self):
        f = self.facts["J00009", 1]
        link = self.link("J00009", 1, "retention")
        self.assertEqual(self.quote(link["source_id"]), "地区管理局")
        self.assertEqual(f["fact"]["times"], ["5年"])
        self.assertFalse(any("10个工作日" in self.quote(k) for k in f["evidence_ids"]))

    def test_declaration_binds_alias_and_long_name_to_one_group(self):
        f = self.facts["J00024", 2]
        links = [l for l in f["links"] if l["rule"] == "alias"]
        self.assertEqual(len({l["context_id"] for l in links}), 1)
        self.assertEqual({self.quote(l["source_id"]) for l in links}, {"外航", "外国航空运输企业"})
        self.assertEqual(f["fact"]["actors"], ["其本国政府"])
        self.assertEqual(self.quote(self.link("J00024", 2, "possessive")["source_id"]), "外国航空运输企业")

    def test_exception_is_local_despite_repeated_terms(self):
        key = self.link("J00025", 3, "exception")["source_id"]
        self.assertEqual(self.jobs["J00025"]["text"].count(self.quote(key)), 3)
        self.assertEqual(self.spans[key]["start_offset"], 222)

    def test_technical_paths_have_distinct_conditions_and_shared_scope(self):
        a, b = [self.link("J00027", i, "opening") for i in (3, 4)]
        self.assertEqual(a["source_id"], b["source_id"])
        self.assertIn("1 至9 座", self.quote(a["source_id"]))
        alt = self.link("J00027", 3, "alternative")
        trigger = self.link("J00027", 4, "trigger")
        self.assertEqual(self.quote(alt["source_id"]), "如果" + self.quote(trigger["source_id"]))
        self.assertEqual(alt["context_id"], trigger["context_id"])

    def test_references_within_literal_facts(self):
        area = self.link("J00021", 1, "previous_scope")
        self.assertIn("指定吸烟区除外", self.quote(area["source_id"]))
        unit = self.link("J00016", 0, "same_noun")
        self.assertEqual(self.quote(unit["mention_id"]), "该" + self.quote(unit["source_id"]))

    def test_unconfirmed_roles_cannot_be_used_as_proof(self):
        for k, count in [(("J00020", 0), 3), (("J00023", 3), 1)]:
            f = self.facts[k]
            uncertain = [l for l in f["links"] if l["status"] == "candidate"]
            self.assertEqual(len(uncertain), count)
            self.assertEqual(set(f["remaining"]), {l["field"] for l in uncertain})
            for l in uncertain:
                self.assertNotIn(l["field"], f["field_support"])
                self.assertNotIn(l["source_id"], f["evidence_ids"])
                self.assertIn(l["source_id"], f["candidate_roles"]["candidate"])
        action = self.link("J00023", 3, "amount")
        self.assertEqual(list(map(self.quote, action["part_ids"])), ["处以", "罚款"])
        self.assertEqual(self.quote(action["context_id"]), "1万元以上3万元以下")

    def test_quarantine_has_no_evidence(self):
        f = self.facts["J00023", 0]
        self.assertEqual(f["status"], "quarantine")
        self.assertFalse(f["links"] or f["evidence_ids"] or f["field_support"])

    def rerun(self, job, i, replacements):
        # Substitute adversarial wording in a private copy, then re-anchor the simulated rows.
        seg = deepcopy(self.jobs[job])
        text = seg["text"]
        rows = [deepcopy(r) for (j, n), r in self.rows.items() if j == job and n <= i]
        for before, after in replacements:
            self.assertIn(before, text)
            text = text.replace(before, after, 1)
            for row in rows:
                row["fact"]["quote"] = row["fact"]["quote"].replace(before, after, 1)
        digest = ev.pilot.sha(text.encode())
        seg.update(text=text, start=0, end=len(text), body_sha256=digest)
        source = dict(seg, body_text=text, path="fixture", file_sha256=digest,
                      url="https://example.invalid/fixture", page_start=None)
        index = ev.Index({seg["unit_id"]: source})
        for r in rows:
            q = r["fact"]["quote"]
            a = text.index(q)
            span = dict(unit_id=seg["unit_id"], body_sha256=digest, start=a, end=a+len(q))
            r["fact"]["source_span"] = r["support"]["span"] = span
        current = next(r for r in rows if r["index"] == i)
        return ev.Resolve(index, seg, current, rows).resolve()

    def test_competing_systems_or_a_changed_channel(self):
        for changes in [[("信息系统上报", "信息系统和备用信息系统上报")],
                        [("可以使用传真", "可以改用另一信息系统或使用传真")]]:
            f = self.rerun("J00033", 2, changes)
            self.assertEqual(f["status"], "hold")
            self.assertEqual(f["remaining"], ["materials[0]"])

    def test_retention_actor_change(self):
        f = self.rerun("J00009", 1, [("一并整理归档保存", "转交另一机构一并整理归档保存")])
        self.assertEqual(f["status"], "hold")

    def test_boundary_breaks_exception(self):
        f = self.rerun("J00025", 3, [("者除外。", "者除外。\n(9) ")])
        self.assertEqual(f["status"], "hold")

    def test_no_borrowing_or_guessing(self):
        root, current = [self.rows["J00033", i] for i in range(2)]
        job = next(j for j, _ in self.plan if j["job_id"] == root["job_id"])
        plan = self.plan + [(dict(job, job_id="other"), root["sample_id"])]
        for alternatives in [[], [dict(root, job_id="other")],
                             [dict(root, route="quarantine", support=None)],
                             [root, dict(root, index=99)]]:
            facts, _ = ev.build(plan, alternatives+[current])
            self.assertEqual(facts[-1]["status"], "hold")
            self.assertEqual(facts[-1]["links"][0]["rule"], "unresolved")

    def test_tampering_and_repetition_rejected(self):
        root = self.rows["J00033", 0]
        changed = deepcopy(root)
        changed["fact"]["source_span"]["start"] += 1
        for rows in [[changed], [root, root], [dict(root, review_status="approved")]]:
            with self.assertRaises(ValueError):
                ev.build(self.plan, rows)
        plan = deepcopy(self.plan)
        next(j for j, _ in plan if j["job_id"] == "J00033")["targets"][0]["doc_version_id"] = "changed"
        with self.assertRaises(ValueError):
            ev.build(plan, [root])

    def test_export_is_queryable_and_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard.save(self.plan, self.records, root)
            dbfile = root / "context" / "多证据关联.sqlite3"
            self.assertTrue(dbfile.exists() and (root / "复验统计.json").exists())
            with closing(sqlite3.connect(dbfile)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(db.execute("SELECT count(*) FROM facts").fetchone()[0], len(self.facts))
                self.assertEqual(db.execute("SELECT count(*) FROM evidence").fetchone()[0], len(self.spans))
                self.assertEqual(db.execute("SELECT count(*) FROM supports WHERE role LIKE 'candidate%'").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM candidates WHERE role='candidate'").fetchone()[0], 4)
                self.assertEqual(dict(db.execute("SELECT status,count(*) FROM links GROUP BY status")),
                                 {"linked": 17, "candidate": 4})


if __name__ == "__main__":
    unittest.main()
