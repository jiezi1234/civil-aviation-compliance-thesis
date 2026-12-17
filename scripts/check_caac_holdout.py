"""Offline holdout integrity and scoring regression tests."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import unittest

import caac_batch as batch
import caac_holdout as h
import caac_holdout_run as run
import caac_holdout_score as sc


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan, cls.labels = run.frozen()
        cls.panel = json.loads(h.PANEL.read_bytes())["samples"]
        cls.refs = cls.labels["samples"]

    def test_split(self):
        old = [seg for j,_ in batch.load_plan() for seg in j["targets"]+j["context_only"]]
        targets = [t for j,_ in self.plan for t in j["targets"]]
        for field in ("doc_version_id","unit_id","body_sha256"):
            self.assertEqual(len({t[field] for t in targets}),24)
            self.assertFalse({t[field] for t in targets} & {s[field] for s in old if field in s})
        self.assertEqual(len({s["source_id"] for s in self.panel}),24)
        self.assertEqual(len({s["file_sha256"] for s in self.panel}),24)
        self.assertEqual(Counter(s["section"] for s in self.panel),dict(FLFG=6,MHGZ=9,GFXWJ=9))
        self.assertTrue(h.similar(h.family("某某管理办法（2020年修订版）"),h.family("关于修改《某某管理办法》的决定")))

    def test_model_payload(self):
        for job,_ in self.plan:
            _,body = batch.request(job,h.p.route(job),{})
            text = batch.encode(body)
            self.assertNotIn("coreference",text)
            self.assertNotIn("sample_id",text)
            self.assertNotIn("预标注",text)
            self.assertNotIn("参考动作",text)
            self.assertNotIn(run.LABEL_SHA,text)

    def test_all_failures_still_count(self):
        report,_ = sc.analyze(self.labels,[],{}, {})
        scores = report["supported"]["scores"]
        self.assertEqual(scores["action"],sc.metrics(0,0,82))
        self.assertEqual(scores["coref"]["fn"],10)
        self.assertEqual(scores["relation"]["fn"],195)
        self.assertIsNone(scores["action"]["precision"])
        self.assertEqual(scores["action"]["recall"],0)
        self.assertIsNone(sc.compare([],[])["f1"])

    def test_full_score_and_duplicates(self):
        gold = sc.units(self.refs[9]["reference"])
        for values in gold.values():
            if values:
                self.assertEqual(sc.compare(values,values)["f1"],1)
                self.assertEqual(sc.compare(values,values+values[:1])["fp"],1)

    def test_repeated_verb(self):
        first,second = self.refs[5]["reference"]
        correct,wrong = sc.units([first]),sc.units([second])
        self.assertEqual(sc.compare(correct["action"],wrong["action"])["tp"],0)
        self.assertEqual(sc.compare(correct["focuses"],wrong["focuses"])["tp"],1)

    def test_multiple_positions_do_not_earn_credit(self):
        f = {"field_support":{"focus[0]":{"mode":"literal","locations":[[0,2],[4,6]]}}}
        self.assertEqual(sc.location(f,"focus",0,"报告",{}),(-1,-1,"报告"))

    def test_wrong_actor_changes_edge_but_not_mentions(self):
        gold = self.refs[5]["reference"]
        wrong = deepcopy(gold)
        wrong[0]["actors"],wrong[1]["actors"] = wrong[1]["actors"],wrong[0]["actors"]
        a,b = sc.units(gold),sc.units(wrong)
        self.assertEqual(sc.compare(a["mention"],b["mention"])["f1"],1)
        self.assertEqual(sc.compare(a["actors"],b["actors"])["tp"],0)

    def test_candidate_and_linked_are_distinct(self):
        sample = {"field_support":{},"links":[dict(field="actors[0]",part_ids=[],source_id="x",status="candidate")]}
        spans = {"x":dict(start_offset=0,end_offset=3,quote="申请人")}
        self.assertEqual(sc.location(sample,"actors",0,"申请人",spans)[0],-1)
        sample["field_support"]["actors[0]"] = {"mode":"retention"}
        sample["links"][0]["status"] = "linked"
        self.assertEqual(sc.location(sample,"actors",0,"申请人",spans)[0],0)

    def test_coreference_endpoints(self):
        ref = self.refs[4]
        m,s = ref["coreference"][0]
        spans = {k:dict(start_offset=a,end_offset=b,quote=x) for k,(a,b,x) in (("m",m),("s",s))}
        link = dict(rule="same_noun",status="linked",mention_id="m",source_id="s")
        f = dict(fact={"kind":"其他"},links=[link])
        self.assertEqual(sc.evaluate(ref,[f],spans)["scores"]["coref"]["tp"],1)
        link.update(mention_id="s",source_id="m")
        self.assertEqual(sc.evaluate(ref,[f],spans)["scores"]["coref"]["tp"],0)

    @unittest.skipUnless(run.DB.exists(),"No independent ledger")
    def test_posthoc_diagnosis_covers_all_disagreements(self):
        diag = json.loads((h.p.KG/"13-动作差异归因.json").read_bytes())
        self.assertEqual(diag["ledger_sha256"], h.p.sha(run.DB.read_bytes()))
        with closing(sqlite3.connect(run.DB.as_uri()+"?mode=ro",uri=True)) as db:
            records,stats = run.replay(db,self.plan)
        rows,_,_ = run.guard.build(self.plan,records)
        facts,spans = run.links.build(self.plan,rows)
        report,errors = sc.analyze(self.labels,facts,spans,stats)
        for ref,res in zip(self.refs,errors["all"],strict=True):
            related = [e for e in diag["entries"] if e["sample_id"]==ref["sample_id"]]
            for field,items,key in [("reference",ref["reference"],"missed"),
                                    ("output",res["predicted"],"extra")]:
                observed = [v for e in related for v in e[field]]
                self.assertEqual(len(observed),len({v["index"] for v in observed}))
                for v in observed:
                    self.assertEqual(tuple(v["focus"]),tuple(items[v["index"]]["focus"]))
                self.assertCountEqual([(v["kind"],tuple(v["focus"])) for v in observed],
                                      res["errors"]["action"][key])
        self.assertEqual(report["all"]["scores"]["roles_on_matched_actions"]["tp"],
                         report["all"]["scores"]["relation"]["tp"])

    @unittest.skipUnless(run.DB.exists(),"No independent ledger")
    def test_replay_and_totals(self):
        with closing(sqlite3.connect(run.DB.as_uri()+"?mode=ro",uri=True)) as db:
            records,stats = run.replay(db,self.plan)
            self.assertEqual(len(records),24)
            self.assertLessEqual(stats["estimated_yuan"]+stats["held_yuan"],0.30)
        rows,_,_ = run.guard.build(self.plan,[r for r in records if r["state"]=="success"])
        facts,spans = run.links.build(self.plan,rows)
        report,_ = sc.analyze(self.labels,facts,spans,stats)
        for scope in ("all","supported","direct"):
            summary = report[scope]
            for metric in ("action","mention","relation","coref","complete"):
                score = summary["scores"][metric]
                for group in summary["breakdown"].values():
                    for k in ("tp","fp","fn"):
                        self.assertEqual(score[k],sum(s["scores"][metric][k] for s in group.values()))
                base = report["all"]["scores"][metric]
                self.assertEqual(score["tp"]+score["fn"],base["tp"]+base["fn"])


if __name__=="__main__":
    unittest.main()
