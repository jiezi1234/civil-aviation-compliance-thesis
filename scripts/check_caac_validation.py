"""Offline checks of the held-out panel, leakage filters, metrics and run audit."""
from collections import Counter
from copy import deepcopy
import json
import unittest

import caac_validation as v
import caac_validation_run as run
import caac_validation_eval as evaluation
import caac_validation_report as report

p,h=v.p,v.h


def read(path):
    return json.loads(path.read_bytes())


class Freeze(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel = read(v.PANEL)
        cls.labels = read(v.LABELS)
        cls.rows = cls.panel["samples"]

    def test_integrity(self):
        run.check(self.panel,self.labels)
        for name,digest in read(v.LOCK)["files"].items():
            self.assertEqual(digest,p.sha((p.ROOT/name).read_bytes()),name)

    def test_disjoint_from_both_stages(self):
        old = {s["source_id"] for s in read(h.PANEL)["samples"]}
        old.update(json.loads(line)["source_id"] for line in p.SAMPLES.read_text(encoding="utf8").splitlines())
        self.assertFalse(old & {s["source_id"] for s in self.rows})
        self.assertFalse({s["file_sha256"] for s in read(h.PANEL)["samples"]} &
                         {s["file_sha256"] for s in self.rows})

    def test_family_and_text(self):
        old = [s["job"]["targets"][0] for s in read(h.PANEL)["samples"]]
        for s in self.rows:
            t=s["job"]["targets"][0]
            self.assertFalse(any(h.similar(h.family(t["title"]),h.family(other["title"])) or
                                 h.similar(h.article(t["text"]),h.article(other["text"])) for other in old))
            old.append(t)

    def test_groups(self):
        counts = Counter((s["group"],s["section"]) for s in self.rows)
        for name,quotas,_ in v.GROUPS:
            self.assertEqual(tuple(counts[name,k] for k in h.SECTIONS),quotas)

    def test_broken_span(self):
        labels = deepcopy(self.labels)
        labels["samples"][0]["reference"][0]["focus"][0] += 1
        with self.assertRaises(ValueError):
            run.check(self.panel,labels)

    def test_leak(self):
        panel = deepcopy(self.panel)
        panel["excluded_sources"].append(self.rows[0]["source_id"])
        with self.assertRaises(ValueError):
            run.check(panel,self.labels)

    def test_no_reference_fields_in_model_input(self):
        for s in self.rows:
            job=s["job"]
            m=run.ar.messages(job,s["route"],v.a.candidates(job))
            payload=json.loads(m[1]["content"])
            self.assertNotIn("reference",payload)
            self.assertNotIn("note",payload)
            self.assertNotIn("probes",payload)
            self.assertEqual([seg["text"] for seg in job["targets"]],[seg["text"] for seg in payload["targets"]])

    def test_empty_predictions_keep_denominator(self):
        empty = dict(facts=[],spans={})
        m=evaluation.summary(evaluation.evaluate(self.labels,empty))
        self.assertEqual(m["action"]["fn"],68)
        self.assertEqual(m["relation"]["fn"],160)
        self.assertEqual(m["exceptions"]["fn"],5)
        self.assertEqual(m["times"]["fn"],14)

    def test_paired_no_change(self):
        rows=evaluation.evaluate(self.labels,dict(facts=[],spans={}))
        change=evaluation.paired(rows,rows)
        self.assertEqual((change["low"],change["high"]),(0,0))


@unittest.skipUnless((v.OUT/"独立评估统计.json").exists(),"Requires the frozen validation run")
class Results(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report=read(v.OUT/"独立评估统计.json")
        cls.rows=read(v.OUT/"评分差异.json")
        cls.labels=read(v.LABELS)
        cls.base=read(v.OUT/"动作证据.json")
        cls.new=read(v.OUT/"角色证据.json")

    def test_recompute_all(self):
        for key,bundle in (("before",self.base),("after",self.new)):
            scores=evaluation.evaluate(self.labels,bundle)
            self.assertEqual(evaluation.summary(scores),self.report[key])
            self.assertEqual(len(scores),24)

    def test_stable_actions(self):
        for before,after in zip(self.rows["before"],self.rows["after"],strict=True):
            self.assertEqual(before["sample_id"],after["sample_id"])
            self.assertEqual(before["scores"]["action"],after["scores"]["action"])

    def test_counts(self):
        for group in ("before","after","supported"):
            for k,n in (("action",68),("complete",68),("relation",160)):
                s=self.report[group][k]
                self.assertEqual(s["tp"]+s["fn"],n)
        self.assertEqual(sum(t["n"] for t in self.report["group"].values()),24)

    def test_ledger_integrity(self):
        for k in (run.A_DB,run.R_DB):
            self.assertEqual(self.report["ledgers"][k.name],p.sha(k.read_bytes()))
        self.assertEqual(self.report["lock"],p.sha(v.LOCK.read_bytes()))

    def test_review_limit_and_cost(self):
        reviews=Counter()
        for key in ("动作记录","角色记录"):
            for row in read(v.OUT/(key+".json")):
                reviews[row["sample_id"]]+=sum(r["step"]=="review" for r in row["rounds"])
        self.assertTrue(all(n<=1 for n in reviews.values()))
        usage=self.report["usage"]
        self.assertLessEqual(usage["peak_yuan"]+usage["held_yuan"],usage["limit_yuan"])

    def test_probes(self):
        self.assertEqual(self.report["probes"],evaluation.probes(self.labels,self.new,self.rows["after"]))
        self.assertEqual(len(self.report["probes"]),11)

    def test_miss_partition(self):
        for key in ("before","after"):
            rows=self.rows[key]
            counts=Counter(item for row in rows for item in report.diagnose(row))
            stats=self.report[key]
            self.assertEqual(sum(counts.values()),stats["relation"]["fn"])
            self.assertEqual(sum(counts.values())-counts[report.BUCKETS[0]],
                             stats["roles_on_matched_actions"]["fn"])

    def test_gain_and_loss(self):
        gain,loss=report.changes(self.rows["before"],self.rows["after"])
        self.assertEqual(gain-loss,self.report["after"]["relation"]["tp"]-
                         self.report["before"]["relation"]["tp"])
        self.assertEqual(report.changes(self.rows["after"],self.rows["before"]),(loss,gain))

    def test_supplement_keeps_all_actions_and_denominators(self):
        counts,stages,lost=report.stage_diagnostic(read(v.PANEL)["samples"],self.labels["samples"],self.rows)
        pending,details=report.check_decisions(self.new,self.rows,lost)
        self.assertEqual(sum(pending.values()),self.report["roles"]["pending"])
        self.assertEqual(len(details),counts["lost"])
        self.assertEqual(stages[0],self.report["before"]["relation"])
        self.assertEqual(stages[-1],self.report["after"]["relation"])
        self.assertEqual(stages[1]["tp"]+stages[1]["fn"],160)
        self.assertEqual(stages[-1]["tp"]-stages[1]["tp"],counts["gained"]-counts["lost"])
        actions=self.report["after"]["action"]
        self.assertEqual(counts["slots"]+counts["unchanged"],actions["tp"]+actions["fp"])
        self.assertLessEqual(counts["offered"]+counts["unlisted"],
                             self.report["after"]["roles_on_matched_actions"]["fn"])

    def test_anchors(self):
        raw={s["sample_id"]:s["job"]["targets"][0] for s in read(v.PANEL)["samples"]}
        for d in self.new["role_decisions"]:
            s=raw[d["sample_id"]]
            self.assertEqual(s["text"][d["start"]:d["end"]],d["text"])
            self.assertEqual(self.new["spans"][d["evidence_id"]]["unit_id"],s["unit_id"])


if __name__=="__main__":
    unittest.main()
