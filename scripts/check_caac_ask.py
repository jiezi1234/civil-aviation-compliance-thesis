"""Offline tests for stage boundaries. Set CAAC_QA_INTEGRATION=1 on the development server
to also check real Chroma, Neo4j, public model replays and API source lookups."""
import os
import unittest
from types import SimpleNamespace
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from pydantic import ValidationError

import caac_source_graph as sg
from qa_dev import answer,paths
from qa_dev.api import make_app
from qa_dev.corpus import Corpus, separated
from qa_dev.demo import QUESTIONS
from qa_dev.flow import Question, ask, pipeline
from qa_dev.provider import Models, ProviderError, check_vectors
from qa_dev.retrieval import Index

TEXT = "第一条　甲单位负责登记。记录应当归档。"
SOURCE = dict(title="示例",label="第一条",unit_id="one",body_sha256=sg.digest(TEXT),
              span=[0,len(TEXT),TEXT],url="https://example.org")
ROWS = {"E1":SOURCE}


class ModelStub:
    def chat(self,stage,*args):
        if stage=="parse":
            return dict(intent="actor", terms=["登记","虚构"])
        return dict(status="found",citations=["E1.1"],answer="无凭据的推测")

    def embed(self,texts):
        return [[0.5]*1024]


class Boundaries(unittest.TestCase):
    def test_unknown_and_repeated_ids_refused(self):
        for ids in (["E2.1"],["E1.3"],["E1.1","E1.1"],[{}],[]):
            with self.subTest(ids=ids), self.assertRaises(sg.Invalid):
                answer.verify(dict(status="found",citations=ids),ROWS)

    def test_modified_text_refused(self):
        with self.assertRaises(sg.Invalid):
            answer.verify(dict(status="found",citations=["E1.1"]),
                          {"E1":dict(SOURCE,body_sha256="bad")})

    def test_exact_offsets_not_free_generation(self):
        status,c=answer.verify(dict(status="found",citations=["E1.2"],answer="猜测"),ROWS)
        self.assertEqual(status,"source_only")
        self.assertEqual(TEXT[c[0]["start"]:c[0]["end"]],"记录应当归档。")
        self.assertNotIn("猜测",answer.compose(status,c,[]))

    def test_ambiguous_anchor(self):
        corpus=SimpleNamespace(rows={"one":SOURCE,"two":SOURCE})
        self.assertEqual(answer.anchor("第一条说了什么",corpus)[1],"clarify")
        self.assertEqual(answer.anchor("《错误标题》第一条",corpus)[1],"empty")

    def test_no_implicit_anchor(self):
        self.assertEqual(answer.include_anchor("登记",ROWS,["one"],[]),[])
        self.assertEqual(answer.include_anchor("《示例》第一条",ROWS,["one"],[])[0]["origin"],"question")

    def test_invalid_request(self):
        for patch in (dict(hops=4),dict(hops=True),dict(top_k=7),dict(max_paths=11),
                      dict(relations=["FAKE"]),dict(facts={"emergency":"yes"}),
                      dict(facts={"override":True}),dict(approved=True),dict(question=" ")):
            with self.subTest(patch=patch),self.assertRaises(ValidationError):
                Question(**({"question":"何时"}|patch))

    def test_bad_vector(self):
        for vector in ([1.0],[0.0]*1024,[float("nan")]*1024):
            with self.assertRaises(sg.Invalid):
                check_vectors([vector],1)

    def test_unavailable_model(self):
        with self.assertRaises(ProviderError):
            Models({}).embed(["拒绝网络请求"])

    def test_reserved_source(self):
        r=dict(SOURCE,body_sha256="h",file_sha256="f",source_id="s",doc_version_id="v",
               family_sha256="other")
        with self.assertRaises(sg.Invalid):
            separated(r,[r])

    def result(self,mode,reader):
        corpus=SimpleNamespace(rows={"one":SOURCE},release="check",clause=lambda uid:SOURCE)
        index=SimpleNamespace(search=lambda v:[dict(unit_id="one",score=1)])
        flow=pipeline(corpus,index,{},ModelStub(),reader)
        return ask(flow,corpus,Question(question="谁负责登记",mode=mode))

    def test_vector_never_reads_graph(self):
        out=self.result("vector",lambda *args:self.fail("graph access"))
        self.assertEqual(out["terms"],["登记"])
        self.assertEqual(out["paths"],[])
        self.assertFalse(out["published"])

    def test_graph_unavailable_falls_back_explicitly(self):
        def unavailable(*args):
            raise paths.Unavailable()
        out=self.result("hybrid",unavailable)
        self.assertEqual((out["status"],out["degraded"]),("source_only","graph_unavailable"))

    def test_invalid_edge_blocks(self):
        def bad(*args):
            raise sg.Invalid("changed")
        out=self.result("hybrid",bad)
        self.assertEqual(out["status"],"invalid_evidence")
        self.assertNotIn("登记",out["answer"])


@unittest.skipUnless(os.environ.get("CAAC_QA_INTEGRATION")=="1","requires QA development databases")
class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c=Corpus()
        cls.i=Index(cls.c)
        cls.i.open()
        cls.config=dotenv_values(sg.ROOT/".env")
        cls.http=TestClient(make_app(cls.c,cls.i,cls.config))

    def test_index_and_live_graph(self):
        rows=paths.live_paths(self.config,self.c,list(self.c.rows),Question(**QUESTIONS["actor"]))
        self.assertEqual(len({r["sample_id"] for r in rows}),62)
        self.assertEqual(self.http.get("/health").json()["pieces"],98)

    def test_cited_source_and_degradation(self):
        for key,expected in [("actor","N15"),("logic","G02"),("gap","N16")]:
            result=self.http.get("/examples/"+key).json()
            self.assertEqual(result["status"],"source_only")
            self.assertTrue(result["paths"])
            c=result["citations"][0]
            doc=self.http.get("/clauses/"+c["unit_id"]).json()
            self.assertEqual(doc["sample_id"],expected)
            self.assertEqual(doc["span"][2][c["start"]:c["end"]],c["focus"])
            self.assertTrue(all(p["sample_id"]==expected for p in result["paths"]))
        self.assertEqual(self.http.get("/clauses/outside").status_code,404)
        self.assertEqual(self.http.post("/ask",json={"question":"无缓存的其他问题"}).json()["status"],"unavailable")

    def test_two_hop_and_negative_cases(self):
        result=self.http.get("/examples/path").json()
        self.assertEqual(result["status"],"source_only")
        self.assertEqual(result["paths"][0]["source"],"neo4j_cross")
        self.assertEqual(len(result["paths"][0]["steps"]),2)
        self.assertEqual(result["citations"][0]["origin"],"cross")
        for patch,status in [({"hops":1},"insufficient_path"),({"facts":{}},"clarify"),
                             ({"top_k":1},"insufficient_path"),({"relations":[]},"insufficient_path")]:
            self.assertEqual(self.http.post("/ask",json=QUESTIONS["path"]|patch).json()["status"],status)
        self.assertEqual(self.http.get("/examples/outside").json()["status"],"outside")

    def test_budgets_and_shared_retrieval(self):
        req=QUESTIONS["actor"]
        vector=self.http.post("/ask",json=req|{"mode":"vector"}).json()
        hybrid=self.http.post("/ask",json=req|{"max_paths":1,"hops":1}).json()
        self.assertEqual(vector["hits"],hybrid["hits"])
        self.assertEqual(vector["paths"],[])
        self.assertEqual(len(hybrid["paths"]),1)
        self.assertEqual(len(hybrid["paths"][0]["steps"]),1)


if __name__=="__main__":
    unittest.main()
