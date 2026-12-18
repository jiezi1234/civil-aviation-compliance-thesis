"""In-memory fixtures for the future paired QA scorer. No benchmark records are written."""
from __future__ import annotations

from copy import deepcopy
import unittest

import caac_qa_paths as paths
import caac_qa_score as s
from caac_qa_score import sg,sha


def build(db):
    rows,edges=paths.evidence(db)
    units, quotes = [], []
    for key in ("start","form","deadline"):
        r=rows[key]
        units.append(r["unit_id"])
        quotes.append(dict(unit_id=r["unit_id"],doc_version_id=r["doc_version_id"],file_sha256=r["file_sha256"],
                           body_sha256=r["body_sha256"],start=0,end=len(r["body_text"]),quote=r["body_text"]))
    steps = [dict(src=units[i],dst=units[i+1],rel=edges[i]["kind"],proofs=[i,i+1]) for i in range(2)]
    q = dict(id="synthetic01",category="multihop",as_of="2026-12-17",question="程序测试用路径",decision="answer",
             reference="TEST_ONLY",reviewer="SYNTHETIC_UNIT_TEST",status="approved",
             alternatives=[dict(citations=quotes,path=steps)])
    n = dict(q,id="synthetic02",category="insufficient",question="程序测试用缺证",decision="insufficient",
             alternatives=[])
    dataset = dict(snapshot=sg.SNAPSHOT,split="development",items=[q,n])
    cfg = dict(snapshot=sg.SNAPSHOT,base_model="test-only",prompt_sha256=sha("test-only"),
               generator_settings={},k=3,question_sha256=sha(dataset),evidence_tokens=1300)
    yes = dict(id=q["id"],decision="answer",answer="TEST",citations=quotes,path=steps,retrieved=units,
               elapsed_ms=25,evidence_tokens=1100)
    no = dict(id=n["id"],decision="insufficient",answer="TEST_UNKNOWN",citations=[],path=[],retrieved=[],
              elapsed_ms=5,evidence_tokens=0)
    right = dict(method="graph_vector",config=cfg,items=[deepcopy(yes),deepcopy(no)])
    left = dict(method="vector",config=deepcopy(cfg),items=[dict(no,id=q["id"],retrieved=units[0:1]),deepcopy(no)])
    return dataset,left,right


def judge(dataset,*runs):
    questions = s.index(dataset["items"])
    return {sha(x):dict(status="approved",question_sha256=sha(questions[x["id"]]),reviewer="SYNTHETIC_UNIT_TEST",
             correct=questions[x["id"]]["decision"]==x["decision"],critical=False,path_valid=True,
             citation_support=[True]*len(x["citations"])) for run in runs for x in run["items"]}


class Scorer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=sg.readonly()
        cls.addClassCleanup(cls.db.close)

    def setUp(self):
        self.data,self.left,self.right=build(self.db)
        self.r=self.right["items"][0]

    def calc(self,marks=None,formal=False):
        if marks is None:
            marks=judge(self.data,self.left,self.right)
        return s.compare(self.db,self.data,self.left,self.right,marks,formal=formal)

    def right_metrics(self):
        return self.calc()["arms"]["graph_vector"]["overall"]

    def test_pair_and_no_blanket_abstention(self):
        out=self.calc()
        good=out["arms"]["graph_vector"]["overall"]
        no=out["arms"]["vector"]["overall"]
        self.assertEqual(out["wins"],1)
        self.assertEqual(out["ties"],1)
        self.assertEqual(good["latency_ms"],dict(p50=15,p95=25))
        self.assertEqual(good["chain_complete"],1)
        self.assertEqual(good["recall_at_k"],1)
        self.assertEqual(no["recall_at_k"],.333333)
        self.assertEqual(no["answerable_accuracy"],0)
        self.assertEqual(no["accuracy"],.5)
        self.assertIsNone(no["citation_support"])
        self.assertIsNone(no["selective_accuracy"])
        self.assertFalse(out["permits_publication"])

    def test_no_development_data_as_formal(self):
        with self.assertRaises(sg.Invalid):
            self.calc(formal=True)

    def test_cross_version_citation(self):
        self.r["citations"][0]["doc_version_id"]="another file"
        r=self.right_metrics()
        self.assertEqual(r["citation_support"],.666667)
        self.assertEqual(r["critical"],1)
        self.assertEqual(r["chain_complete"],0)

    def test_wrong_quote(self):
        self.r["citations"][1]["quote"]="其他句子"
        self.assertEqual(self.right_metrics()["answerable_accuracy"],0)

    def test_omitted_branch_and_orphan_proof(self):
        self.r["path"][1]["proofs"]=[1]
        self.assertEqual(self.right_metrics()["critical"],1)
        self.r["path"]=[]
        self.assertEqual(self.right_metrics()["chain_complete"],0)

    def test_critical_if_unsupported(self):
        j=judge(self.data,self.left,self.right)
        j[sha(self.r)]["citation_support"][0]=False
        r=self.calc(j)["arms"]["graph_vector"]["overall"]
        self.assertEqual(r["critical"],1)
        self.assertEqual(r["answerable_accuracy"],0)

    def test_judgement_drift(self):
        j=judge(self.data,self.left,self.right)
        self.r["answer"]="CHANGED"
        with self.assertRaises(sg.Invalid):
            self.calc(j)

    def test_positive_without_citations(self):
        self.r.update(citations=[],path=[])
        self.assertEqual(self.right_metrics()["critical"],1)

    def test_wrong_decision_on_negative(self):
        self.right["items"][1].update(decision="answer")
        self.assertEqual(self.right_metrics()["unsafe_answers"],1)

    def test_budget_and_arms(self):
        self.r["evidence_tokens"]=1301
        with self.assertRaises(sg.Invalid):
            self.calc()
        self.r["evidence_tokens"]=800
        self.left["config"]["k"]=1
        with self.assertRaises(sg.Invalid):
            self.calc()

    def test_missing_or_duplicate_result(self):
        self.right["items"].pop()
        with self.assertRaises(sg.Invalid):
            self.calc()
        self.right["items"].append(self.r)
        with self.assertRaises(sg.Invalid):
            self.calc()

    def test_bad_time(self):
        self.r["elapsed_ms"]=-1
        with self.assertRaises(sg.Invalid):
            self.calc()


if __name__=="__main__":
    unittest.main()
