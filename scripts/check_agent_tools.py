"""Offline tests of the four public contracts. The memory graph is a test fixture only."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

import caac_qa_paths as fixture
from check_dialogue_reports import dev_sources
from qa_dev.agent import SEARCH, LOOKUP, FIND, GET, EVENT
from qa_dev.agent_contract import REGISTRY, functions
from qa_dev.agent_tools import Toolset
from qa_dev.cross_store import LimitReached
from qa_dev.demo import AGENT_CASE
from qa_dev.flow import Question


class ToolBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = dev_sources()
        cls.start = cls.s.unit("start")
        cls.form = cls.s.unit("form")

    def tools(self,**kwargs):
        req = kwargs.pop("request",Question(question=AGENT_CASE,facts=fixture.FIX))
        return Toolset(self.s,None,{},None,req,as_of="2026-12-29",allow_local=True,**kwargs)

    def located(self,**kwargs):
        t = self.tools(**kwargs)
        d = t.invoke(LOOKUP,dict(mentions=[EVENT]))
        self.assertEqual(d["status"],"ok")
        self.assertEqual(d["entities"][0]["candidates"][0]["seed_clause_version_ids"],[self.start])
        return t

    def test_strict_tools_and_trusted_context(self):
        self.assertEqual(set(REGISTRY),{SEARCH,LOOKUP,FIND,GET})
        for entry in functions(REGISTRY):
            schema = entry["function"]["parameters"]
            self.assertFalse(schema["additionalProperties"])
            self.assertFalse({"query_text","cypher","release_id","as_of","facts","request_id"} &
                             schema["properties"].keys())
        t = self.tools()
        for name,p in [(None,{}),([],{}),("write",{}),(LOOKUP,dict(mentions=[EVENT],facts={})),
                       (GET,{}),(FIND,dict(start_clause_version_id=self.start,max_hops=True)),
                       (SEARCH,dict(query="不同的问题")),(SEARCH,dict(query=AGENT_CASE,release_id="wrong"))]:
            self.assertEqual(t.invoke(name,p)["status"],"invalid_args")
        with self.assertRaises(LimitReached):
            t.invoke(SEARCH,dict(query=AGENT_CASE))

    def test_search_limits_and_scope(self):
        t = self.tools()
        t.models = SimpleNamespace(embed=lambda texts:[[0.2]])
        ids = [self.start,self.start,self.form]
        t.index = SimpleNamespace(search=lambda _: [dict(unit_id=u,score=1) for u in ids])
        hit = t.invoke(SEARCH,dict(query=AGENT_CASE,document_ids=[t.base.rows[self.start]["source_id"]]))
        self.assertEqual([h["clause_version_id"] for h in hit["hits"]],[self.start])
        self.assertEqual(hit["release_id"],self.s.release)
        self.assertEqual(hit["as_of"],"2026-12-29")
        self.assertEqual(hit["remaining"]["calls"],7)
        self.assertNotIn(self.form,t.seeds)
        self.assertNotEqual(hit["request_id"],self.tools().request_id)

    def test_alias_and_ambiguity_survive_limit(self):
        t = self.tools(request=Question(question="第十四条具体规定什么？"))
        out = t.invoke(LOOKUP,dict(mentions=["第十四条"],limit_per_mention=1))
        self.assertEqual(out["status"],"ambiguous")
        self.assertGreater(out["entities"][0]["total"],1)
        self.assertFalse(t.seeds)
        t = self.tools()
        out = t.invoke(LOOKUP,dict(mentions=[EVENT.removesuffix("事件")],entity_types=["Event"]))
        self.assertEqual(out["status"],"ok")
        self.assertEqual(t.seeds,{self.start})

    def test_no_made_up_or_chained_seed(self):
        t = self.tools()
        args = dict(start_clause_version_id=self.start,max_hops=1)
        self.assertEqual(t.invoke(FIND,args)["status"],"invalid_args")
        t = self.located()
        self.assertEqual(t.invoke(FIND,args|dict(relation_types=["WRITES"]))["status"],"invalid_args")
        self.assertEqual(t.invoke(FIND,args|dict(max_hops=3))["status"],"invalid_args")
        first = t.invoke(FIND,args)
        self.assertEqual(first["paths"][0]["hops"],1)
        self.assertEqual(t.invoke(FIND,args)["status"],"invalid_args")
        # The next clause cannot become a fresh zero-depth start, even after independent recall.
        t.seeds.add(self.form)
        self.assertEqual(t.invoke(FIND,dict(start_clause_version_id=self.form))["status"],"invalid_args")
        self.assertEqual(t.invoke(FIND,args|dict(max_paths=t.max_paths,max_hops=2))["status"],"invalid_args")
        second = t.invoke(FIND,dict(start_clause_version_id=self.start,max_hops=2))
        self.assertEqual((second["paths"][0]["hops"],t.depth,t.path_count),(2,2,2))

    def test_inventory_only_articles_are_not_granted(self):
        cat = self.s.explorer.catalog
        uid = next(u for u in cat.rows if u not in cat.members and u not in self.s.base.rows)
        row = cat.rows[uid]
        address = f'《{row["title"]}》{row["label"]}'
        t = self.tools(request=Question(question=address))
        out = t.invoke(LOOKUP,dict(mentions=[address]))
        self.assertNotIn(uid,t.granted)
        self.assertNotIn(uid,str(out))
        self.assertEqual(t.invoke(GET,dict(clause_version_ids=[uid]))["status"],"empty")

    def test_round_trip_evidence_and_partial_results(self):
        t = self.located()
        out = t.invoke(FIND,dict(start_clause_version_id=self.start))
        path, = out["paths"]
        self.assertEqual(len(path["clause_version_ids"]),5)
        eids = [e for step in path["steps"] for e in step["evidence_ids"]]
        self.assertEqual(len(set(eids)),8)
        read = t.invoke(GET,dict(evidence_ids=eids+["unknown"]))
        self.assertEqual(read["unresolved_ids"],["unknown"])
        self.assertEqual(read["status"],"partial")
        self.assertEqual(read["request_id"],out["request_id"])
        texts = {c["clause_version_id"]:c["text"] for c in read["clauses"]}
        self.assertEqual(set(texts),set(path["clause_version_ids"]))
        self.assertEqual(read["remaining"]["citations"],0)
        for item in read["evidence"]:
            self.assertEqual(texts[item["clause_version_id"]][item["start"]:item["end"]],item["quote"])
        # Evidence IDs do not confer access in a different turn.
        self.assertEqual(self.tools().invoke(GET,dict(evidence_ids=eids))["status"],"empty")

    def test_piece_drift_and_edited_proof(self):
        t = self.located()
        t.models = SimpleNamespace(embed=lambda texts:[[0.2]])
        t.index = SimpleNamespace(search=lambda _: [dict(unit_id=self.start,chunk_id="bad",score=1)])
        t.base = SimpleNamespace(release=t.base.release,rows=t.base.rows,
                                 pieces={"bad":{"unit_id":self.start,"body_sha256":"drift"}})
        self.assertEqual(t.invoke(SEARCH,dict(query=AGENT_CASE))["status"],"invalid_evidence")
        t = self.located()
        t.invoke(FIND,dict(start_clause_version_id=self.start))
        key = next(iter(t.proofs))
        t.proofs[key] = dict(t.proofs[key],version="wrong")
        self.assertEqual(t.invoke(GET,dict(evidence_ids=[key]))["status"],"invalid_evidence")
        self.assertFalse(t.read)

    def test_effective_dates_and_release_drift(self):
        t = self.located()
        t.base = SimpleNamespace(release=t.base.release,rows=deepcopy(t.base.rows))
        t.base.rows[self.start].update(effective_from="2025-01-01",effective_to="2026-12-28")
        self.assertEqual(t.invoke(GET,dict(clause_version_ids=[self.start]))["status"],"invalid_evidence")
        t.base.rows[self.start]["effective_to"] = "2026-12-29"
        out = t.invoke(GET,dict(clause_version_ids=[self.start]))
        self.assertEqual(out["clauses"][0]["validity"],"bounded")
        t.base.release = "other"
        self.assertEqual(t.invoke(GET,dict(clause_version_ids=[self.start]))["status"],"invalid_evidence")

    def test_time_and_quantity_limits(self):
        t = self.tools(time_limit=0)
        self.assertEqual(t.invoke(LOOKUP,dict(mentions=[EVENT]))["status"],"timeout")
        req = Question(question=AGENT_CASE,facts=fixture.FIX,top_k=2,max_paths=1)
        t = self.located(request=req)
        path = t.invoke(FIND,dict(start_clause_version_id=self.start))["paths"][0]
        self.assertEqual(t.remaining()["paths"],0)
        self.assertEqual(t.invoke(GET,dict(clause_version_ids=path["clause_version_ids"]))["status"],
                         "budget_exceeded")
        self.assertFalse(t.read)

    def test_vector_no_graph(self):
        t = self.tools(request=Question(question=AGENT_CASE,mode="vector"))
        self.assertEqual(t.invoke(LOOKUP,dict(mentions=[EVENT]))["status"],"invalid_args")
        self.assertEqual(t.invoke(FIND,dict(start_clause_version_id=self.start))["status"],"invalid_args")
        self.assertFalse(t.graph_calls)


if __name__=="__main__":
    unittest.main()
