"""Fourth panel checks. Runs offline and never changes the lock, scores or ledgers."""
import asyncio
from collections import Counter
from contextlib import closing
from copy import deepcopy
import json
import re
import unittest

import caac_fourth_eval as ev
import caac_fourth_report as report

run,v,p,h,score=ev.run,ev.v,ev.p,ev.v.h,ev.score
read=lambda path:json.loads(path.read_bytes())


class Freeze(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel=read(v.PANEL)
        cls.labels=read(v.LABELS)
        cls.samples=cls.panel["samples"]
        cls.old=[x for f in (h.PANEL,v.v.PANEL,v.third.PANEL) for x in read(f)["samples"]]

    def test_locked(self):
        run.check(self.panel,self.labels)
        for f,sha in read(v.LOCK)["files"].items():
            self.assertEqual(sha,p.sha((p.ROOT/f).read_bytes()),f)

    def test_prior_sources(self):
        self.assertEqual(len(self.panel["excluded_sources"]),99)
        self.assertTrue(set(read(v.third.PANEL)["excluded_sources"])<=set(self.panel["excluded_sources"]))
        for k in ("source_id","file_sha256"):
            self.assertFalse({s[k] for s in self.samples}&{s[k] for s in self.old})

    def test_near_duplicates(self):
        previous=[s["job"]["targets"][0] for s in self.old]
        for s in self.samples:
            t=s["job"]["targets"][0]
            self.assertFalse(any(h.similar(h.family(t["title"]),h.family(u["title"])) or
                                 h.similar(h.article(t["text"]),h.article(u["text"])) for u in previous))
            previous.append(t)

    def test_quotas(self):
        counts=Counter((s["group"],s["section"]) for s in self.samples)
        for name,expected in v.GROUPS:
            self.assertEqual(tuple(counts[name,k] for k in ("MHGZ","GFXWJ")),expected)
        self.assertEqual(Counter(s["section"] for s in self.samples),dict(MHGZ=12,GFXWJ=12))

    def test_invalid_reference(self):
        labels=deepcopy(self.labels)
        labels["samples"][0]["reference"][0]["focus"][0]+=1
        with self.assertRaises(ValueError):
            run.check(self.panel,labels)

    def test_prior_leakage(self):
        panel=deepcopy(self.panel)
        panel["excluded_sources"].append(self.samples[0]["source_id"])
        with self.assertRaises(ValueError):
            run.check(panel,self.labels)

    def test_input_separation(self):
        for s in self.samples:
            job=s["job"]
            content=run.third.prior.ar.messages(job,s["route"],v.a.candidates(job))[1]["content"]
            obj=json.loads(content)
            for k in ("reference","note","group","probes","protocol","sample_id"):
                self.assertNotIn(k,obj)
            self.assertEqual([t["text"] for t in job["targets"]],[t["text"] for t in obj["targets"]])

    def test_empty_prediction(self):
        empty=dict(facts=[],spans={})
        rows=score.evaluate(self.labels,empty)
        s=score.summary(rows)
        self.assertEqual((s["action"]["fn"],s["relation"]["fn"],s["complete"]["fn"]),(87,228,87))
        self.assertFalse(any(x["passed"] for x in ev.third.probes(self.labels,rows,empty)))

    def test_reference_groups(self):
        refs={r["sample_id"]:r["reference"] for r in self.labels["samples"]}
        for x in self.labels["probes"]:
            if x["test"]=="group":
                for idx in x["indices"]:
                    self.assertTrue(all(m in refs[x["sample"]][idx]["conditions"] for m in x["members"]))

    def test_flat_role_lists_are_not_group_proof(self):
        fake=[dict(sample_id=s["sample_id"],predicted=s["reference"]) for s in self.labels["samples"]]
        probes=ev.third.probes(self.labels,fake,dict(facts=[]))
        self.assertEqual(len(probes),35)
        self.assertEqual(sum(x["passed"] for x in probes),32)
        self.assertEqual({x["test"] for x in probes if not x["passed"]},{"group"})


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan,cls.initial,cls.actions,cls.roles,cls.usage=asyncio.run(run.run())
        cls.rows=report.read("分阶段评分")
        cls.stats=report.read("独立评估统计")
        cls.info=report.read("补充诊断")
        cls.prior=report.read("原版局部证据")
        cls.data=report.read("主体与条件证据")
        cls.g=report.read("候选子图")
        cls.labels=read(v.LABELS)

    def test_exact_replay(self):
        current=ev.analyze(self.plan,self.initial,self.actions,self.roles,self.usage,write=False)
        self.assertEqual(json.loads(json.dumps(current)),self.stats)

    def test_recorded_results(self):
        self.assertEqual(report.read("动作记录"),self.actions)
        self.assertEqual(report.read("角色记录"),self.roles)
        self.assertEqual(json.loads(json.dumps(self.initial)),report.read("动作证据"))

    def test_offline_only(self):
        self.assertEqual(self.stats["lock"],p.sha(v.LOCK.read_bytes()))
        for dbpath in (run.A_DB,run.R_DB):
            self.assertEqual(self.stats["ledgers"][dbpath.name],p.sha(dbpath.read_bytes()))
            with closing(run.rr.read_db(dbpath)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
                self.assertEqual(db.execute("SELECT count(*) FROM calls WHERE state='sending'").fetchone()[0],0)

    def test_shared_budget(self):
        held=0
        for path in (run.A_DB,run.R_DB):
            with closing(run.rr.read_db(path)) as db:
                held+=sum(run.flash.totals(db))
        self.assertLessEqual(held,run.MAX)
        self.assertAlmostEqual(held/run.flash.SCALE,self.usage["held_yuan"]+self.usage["peak_yuan"])

    def test_review_limit(self):
        reviewed=Counter(r["sample_id"] for r in self.actions+self.roles for x in r["rounds"] if x["step"]=="review")
        self.assertTrue(all(n<=1 for n in reviewed.values()))

    def test_no_secret_in_artifacts(self):
        for file in v.OUT.iterdir():
            if file.is_file():
                self.assertFalse(re.search(rb"sk-[A-Za-z0-9_-]{24,}",file.read_bytes()),file.name)

    def test_denominators(self):
        for name in ev.STAGES:
            self.assertEqual(len(self.rows[name]),24)
            for field,n in (("action",87),("relation",228),("complete",87)):
                m=self.stats["stats"][name][field]
                self.assertEqual(m["tp"]+m["fn"],n)

    def test_all_probes(self):
        self.assertEqual(set(self.stats["probes"]),set(ev.STAGES[1:]))
        for stage,checks in self.stats["probes"].items():
            self.assertEqual(len(checks),35)
            self.assertEqual([d["desc"] for d in checks],[d["desc"] for d in self.labels["probes"]])

    def test_diagnostics(self):
        info=report.diagnostics(self.rows,self.stats,self.data,self.g)
        self.assertEqual(info,self.info)
        self.assertEqual(sum(info["counts"].values()),24)
        self.assertEqual(sum(info["missing"]["current"].values()),self.stats["stats"]["current"]["relation"]["fn"])

    def test_group_counts(self):
        for dim in ("section","group","route"):
            for stage in report.FOCUS:
                for k in ("tp","fp","fn"):
                    n=sum(g[stage]["relation"][k] for g in self.stats[dim].values())
                    self.assertEqual(n,self.stats["stats"][stage]["relation"][k])

    def test_paired(self):
        pair=ev.paired(self.rows["prior"],self.rows["current"])
        self.assertEqual(pair,self.stats["paired"]["prior_to_current"])
        self.assertEqual(len(pair["omit"]),24)
        self.assertEqual(pair["interval"]["draws"],5000)

    def test_same_action_positions(self):
        self.assertEqual([f.get("action") for f in self.data["facts"]],[f.get("action") for f in self.prior["facts"]])

    def test_graph(self):
        active={f["job_id"] for f in self.initial["facts"]}
        plan=[(j,s) for j,s in self.plan if j["job_id"] in active]
        ev.audit.verify(plan,self.prior,self.data,self.g)
        self.assertEqual(len(self.g["action_nodes"]),self.stats["nodes"])

    def test_only_valid_members(self):
        admitted=ev.audit.v10.admitted(self.data,self.g)
        self.assertEqual(json.loads(json.dumps(score.evaluate(self.labels,admitted))),self.rows["graph"])
        self.assertTrue(all(f["status"] in ("direct","multi") and not f["action"]["warnings"] for f in admitted["facts"]))

    def test_invalid_role_pass_does_not_promote(self):
        blocked=set(self.stats["unavailable_roles"])-set(self.stats["roles_partial"])
        for f in self.data["facts"]:
            if f["sample_id"] in blocked and f.get("action"):
                self.assertNotIn(f["action"]["action_id"],self.g["action_nodes"])

    def test_no_annotation_fields(self):
        for b in (self.initial,self.data,self.g):
            self.assertFalse({"reference","labels","probes"}&b.keys())


if __name__=="__main__":
    unittest.main()
