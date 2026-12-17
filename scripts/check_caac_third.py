"""Frozen-panel isolation, scoring, raw evidence, budget and regression checks. Never contacts a model."""
from collections import Counter
from copy import deepcopy
import json
import unittest

import caac_third_eval as ev
import caac_third_replay as replay
import caac_third_run as run

v,p,h,score=run.v,run.p,run.h,ev.score


def read(path):
    return json.loads(path.read_bytes())


def data(name):
    return read(v.OUT/(name+".json"))


class Freeze(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel=read(v.PANEL)
        cls.labels=read(v.LABELS)
        cls.rows=cls.panel["samples"]

    def test_integrity(self):
        run.check(self.panel,self.labels)
        for name,digest in read(v.LOCK)["files"].items():
            self.assertEqual(digest,p.sha((p.ROOT/name).read_bytes()),name)

    def test_both_panels_disjoint(self):
        old=read(v.v.PANEL)["samples"]+read(h.PANEL)["samples"]
        for key in ("source_id","file_sha256"):
            self.assertFalse({s[key] for s in old}&{s[key] for s in self.rows})
        self.assertTrue(set(read(v.v.PANEL)["excluded_sources"])<=set(self.panel["excluded_sources"]))

    def test_near_duplicates(self):
        previous=[s["job"]["targets"][0] for s in read(h.PANEL)["samples"]+read(v.v.PANEL)["samples"]]
        for s in self.rows:
            t=s["job"]["targets"][0]
            self.assertFalse(any(h.similar(h.family(t["title"]),h.family(other["title"])) or
                                 h.similar(h.article(t["text"]),h.article(other["text"])) for other in previous))
            previous.append(t)

    def test_quota(self):
        counts=Counter((s["group"],s["section"]) for s in self.rows)
        for name,quotas,_ in v.GROUPS:
            self.assertEqual(tuple(counts[name,k] for k in h.SECTIONS),quotas)

    def test_broken_reference(self):
        labels=deepcopy(self.labels)
        labels["samples"][0]["reference"][0]["focus"][0]+=1
        with self.assertRaises(ValueError):
            run.check(self.panel,labels)

    def test_leak(self):
        panel=deepcopy(self.panel)
        panel["excluded_sources"].append(self.rows[0]["source_id"])
        with self.assertRaises(ValueError):
            run.check(panel,self.labels)

    def test_no_reference_in_model_input(self):
        for s in self.rows:
            job=s["job"]
            m=run.prior.ar.messages(job,s["route"],v.a.candidates(job))
            payload=json.loads(m[1]["content"])
            for key in ("reference","note","probes","group"):
                self.assertNotIn(key,payload)
            self.assertEqual([seg["text"] for seg in job["targets"]],[seg["text"] for seg in payload["targets"]])

    def test_denominator_empty(self):
        empty=dict(facts=[],spans={})
        stats=score.summary(score.evaluate(self.labels,empty))
        self.assertEqual(stats["action"]["fn"],79)
        self.assertEqual(stats["relation"]["fn"],197)

    def test_predeclared_probes(self):
        refs={s["sample_id"]:s["reference"] for s in self.labels["samples"]}
        self.assertEqual(len(self.labels["probes"]),22)
        for item in self.labels["probes"]:
            events=[refs[item["sample"]][i] for i in item["indices"]]
            self.assertGreater(len(events),0)
            if item["test"]=="group":
                self.assertIn(item["logic"],("all","any"))
                for e in events:
                    self.assertTrue(all(m in e["conditions"] for m in item["members"]))

    def test_missing_actions_never_pass_field_or_group_checks(self):
        empty=dict(facts=[],spans={})
        rows=score.evaluate(self.labels,empty)
        self.assertFalse(any(x["passed"] for x in ev.probes(self.labels,rows,empty)))

    def test_perfect_role_fields_need_group_proof(self):
        fake=[dict(sample_id=s["sample_id"],predicted=s["reference"]) for s in self.labels["samples"]]
        for probe in ev.probes(self.labels,fake,dict(facts=[])):
            self.assertEqual(probe["passed"],probe["test"]!="group")

    def test_wrong_operator_or_order(self):
        event=dict(kind="要求",focus=[1,2,"甲"])
        members=[[4,5,"乙"],[6,7,"丙"]]
        terms=[dict(start=a,end=b,text=k) for a,b,k in members]
        g=dict(axis="conditions",logic="any",members=["a"],alternatives=terms.copy())
        f=dict(action=dict(focus=dict(start=1,end=2,text="甲"),action_id="a",group_ids=["g"]),sample_id="S",
               fact=dict(kind="要求"))
        raw=dict(facts=[f],groups=dict(g=g),role_decisions=[dict(d,action_id="a",role="条件",status="applies")
                                                          for d in terms])
        def check(allowed=None):
            return ev.group_match(raw,"S",event,dict(logic="any",members=members),allowed)["passed"]
        self.assertTrue(check())
        self.assertFalse(check(set()))
        g["logic"]="all"
        self.assertFalse(check())
        g["logic"]="any"
        g["alternatives"].reverse()
        self.assertFalse(check())
        g["alternatives"].reverse()
        raw["role_decisions"].pop()
        self.assertFalse(check())


@unittest.skipUnless((v.OUT/"独立评估统计.json").exists(),"Requires the frozen ledgers")
class Results(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report=data("独立评估统计")
        cls.rows=data("分阶段评分")
        cls.labels=read(v.LABELS)
        cls.base=data("动作证据")
        cls.new=data("作用范围证据")
        cls.graph=data("候选子图")

    def test_recompute(self):
        for k,bundle in (("initial",self.base),("roles",data("旧版角色证据")),("scope",self.new)):
            self.assertEqual(score.summary(score.evaluate(self.labels,bundle)),self.report["stats"][k])

    def test_stable_actions(self):
        for a,b,c in zip(self.rows["initial"],self.rows["roles"],self.rows["recheck"],strict=True):
            self.assertEqual(a["scores"]["action"],b["scores"]["action"])
            self.assertEqual(b["scores"]["action"],c["scores"]["action"])
        for a,b in zip(self.rows["events"],self.rows["scope"],strict=True):
            self.assertEqual(a["scores"]["action"],b["scores"]["action"])

    def test_counts(self):
        for stage in ev.STAGES:
            self.assertEqual(len(self.rows[stage]),24)
            for k,n in (("action",79),("complete",79),("relation",197)):
                s=self.report["stats"][stage][k]
                self.assertEqual(s["tp"]+s["fn"],n)
        for key in ("section","group"):
            self.assertEqual(sum(t["n"] for t in self.report[key].values()),24)

    def test_ledger_integrity(self):
        for k in (run.A_DB,run.R_DB):
            self.assertEqual(self.report["ledgers"][k.name],p.sha(k.read_bytes()))
        self.assertEqual(self.report["lock"],p.sha(v.LOCK.read_bytes()))

    def test_review_limit_and_cost(self):
        reviews=Counter()
        for key in ("动作记录","角色记录"):
            for row in data(key):
                reviews[row["sample_id"]]+=sum(r["step"]=="review" for r in row["rounds"])
        self.assertTrue(all(n<=1 for n in reviews.values()))
        usage=self.report["usage"]
        self.assertLessEqual(usage["peak_yuan"]+usage["held_yuan"],usage["limit_yuan"])
        self.assertEqual(usage["calls"],usage["actions"]["calls"]+usage["roles"]["calls"])

    def test_probes(self):
        for k,allowed in (("scope",None),("admitted",self.graph["action_nodes"])):
            self.assertEqual(self.report["probes"][k],ev.probes(self.labels,self.rows[k],self.new,allowed))

    def test_score_deltas(self):
        for pair,report in self.report["paired"].items():
            x,y=pair.split("_to_")
            self.assertEqual(ev.audit.prev.changes(self.rows[x],self.rows[y]),report["changes"])
            a,b=self.report["stats"][x]["relation"],self.report["stats"][y]["relation"]
            self.assertEqual(b["tp"]-a["tp"],report["changes"]["gained"]-report["changes"]["lost"])
            self.assertEqual(b["fp"]-a["fp"],report["changes"]["introduced"]-report["changes"]["removed"])

    def test_sensitivity_keeps_main_result(self):
        stats=data("补充诊断")["leave_one_out"]
        self.assertEqual(len(stats),24)
        for row in self.rows["scope"]:
            for key in ("tp","fp","fn"):
                self.assertEqual(stats[row["sample_id"]][key]+row["scores"]["relation"][key],
                                 self.report["stats"]["scope"]["relation"][key])

    def test_repeated_resampling(self):
        self.assertEqual(self.report["paired"]["roles_to_scope"]["interval"],
                         score.paired(self.rows["roles"],self.rows["scope"]))

    def test_source_anchors(self):
        raw={s["sample_id"]:s["job"]["targets"][0] for s in read(v.PANEL)["samples"]}
        for d in self.new["role_decisions"]:
            s=raw[d["sample_id"]]
            self.assertEqual(s["text"][d["start"]:d["end"]],d["text"])
            self.assertEqual(self.new["spans"][d["evidence_id"]]["unit_id"],s["unit_id"])

    def test_preview_membership(self):
        ids=self.graph["action_nodes"]
        self.assertEqual(len(ids),self.report["actions_in_preview"])
        admitted=[f for f in self.new["facts"] if f.get("action",{}).get("action_id") in ids]
        self.assertTrue(all(f["status"] in ("direct","multi") and f["review_status"]=="pending" for f in admitted))
        self.assertEqual(score.summary(score.evaluate(self.labels,dict(self.new,facts=admitted))),
                         self.report["stats"]["admitted"])

    def test_no_unavailable_in_preview(self):
        blocked=self.report["unavailable"]
        for f in self.new["facts"]:
            if f["sample_id"] in blocked and f["fact"]["kind"] in ("要求","后果"):
                self.assertEqual(f["status"],"hold")
                self.assertFalse(any(f["fact"][k] for k in score.score.ROLES))

    def test_integrity_of_evidence_and_graph(self):
        ev.audit.verify(self.new,self.graph)

    def test_missing_span_compatibility(self):
        wrapped,n=replay.adapt(self.base)
        self.assertEqual(n,6)
        self.assertEqual(json.dumps(wrapped),json.dumps(self.base))
        for f in wrapped["facts"]:
            if "source_span" not in f["fact"]:
                self.assertIsNone(f["fact"]["source_span"])
                self.assertNotIn("source_span",f["fact"])
                with self.assertRaises(KeyError):
                    _=f["fact"]["unknown"]

    def test_cannot_hide_missing_action_evidence(self):
        altered=deepcopy(self.base)
        f=next(x for x in altered["facts"] if x.get("action"))
        del f["fact"]["source_span"]
        with self.assertRaises(ValueError):
            replay.adapt(altered)

    def test_restored_groups_never_admitted(self):
        for name in ("旧版角色证据","作用范围证据"):
            b=data(name)
            held_keys={k for f in b["facts"] if f["sample_id"] in self.report["unavailable"]
                       for k in f.get("action",{}).get("group_ids",[])}
            self.assertEqual(len(held_keys),2)
            for k in held_keys:
                self.assertEqual(self.base["groups"][k],b["groups"][k])
                self.assertNotIn(k,self.graph["groups"])
            self.assertFalse(replay.restore_held(b,self.base,self.report["unavailable"]))


if __name__=="__main__":
    unittest.main()
