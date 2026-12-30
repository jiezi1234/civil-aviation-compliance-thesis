"""Deterministic failures in the same model, retrieval and tool boundaries as /ask."""
import asyncio
import json
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx

import caac_source_graph as sg
from check_agent_api import response, tool_call
from check_agent_decision import HIT, Scripted, fixture
from qa_dev.agent import GET
from qa_dev.agent_tools import Toolset
from qa_dev.corpus import WIDTH
from qa_dev.development_index import DevelopmentIndex
from qa_dev.flow import Question, run_scoped
from qa_dev.provider import Models, ProviderError
from qa_dev.resilience import Budget, Limits, Runtime


PRIVATE = "not-for-logs-or-history"
QUERY = "谁办理登记？"


def complete(value):
    message = SimpleNamespace(content=json.dumps(value))
    return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop",message=message)],usage=None)


def embedding():
    return SimpleNamespace(data=[SimpleNamespace(index=0,embedding=[0.1]*WIDTH)],usage=None)


def get_call():
    tool = tool_call('{"clause_version_ids":["a"]}')
    tool.function.name = GET
    return response([tool])


def service(runtime, *values, vectors=None, limit=9):
    m = Models({},provider="deepseek",live=True,cache=False,limit=limit,
               budget=Budget(runtime,runtime.limits.turn))
    m.client,m.deepseek = Mock(),Mock()
    m.client.embeddings.create.side_effect = list(vectors) if vectors is not None else [embedding()]
    m.deepseek.chat.completions.create.side_effect = list(values)
    return m


def development():
    sources,_ = fixture()
    base = sources.base
    base.samples = {}
    index = object.__new__(DevelopmentIndex)
    index.corpus,index.chunks = base,{}
    for uid,r in base.rows.items():
        base.pieces[uid] = dict(unit_id=uid,body_sha256=r["body_sha256"],doc_version_id=r["doc_version_id"],
                                start=0,end=len(r["body_text"]))
        index.chunks[uid] = [uid]
    def keywords(query,*,allowed,limit):
        return [dict(unit_id=uid,score=1) for uid in sorted(allowed if allowed is not None else {"a"})]
    index.keywords = SimpleNamespace(search=Mock(side_effect=keywords))
    index.search = Mock(return_value=[dict(unit_id="a",chunk_id="a",score=1)])
    return sources,index


def ask(model,index,sources,**kwargs):
    return run_scoped(sources,Question(question=QUERY,**kwargs),models=model,index=index,reader=lambda *a:[])


class ProviderRecovery(unittest.TestCase):
    def setUp(self):
        self.runtime = Runtime()
        self.s,self.i = development()
        self.parse = complete(dict(intent="lookup",terms=[]))

    def test_timeout_at_each_chat_stage_keeps_candidates_only_and_never_reposts(self):
        for n,stage in enumerate(("parse","agent","select")):
            m = service(self.runtime,*[self.parse,get_call()][:n],httpx.ReadTimeout(PRIVATE))
            out = ask(m,self.i,self.s)
            self.assertNotIn(PRIVATE,str(out))
            self.assertTrue(out["candidate_only"])
            self.assertEqual(out["decision"],dict(action="error",reason="chat_timeout",partial=False))
            self.assertEqual([c["unit_id"] for c in out["citations"]],["a"])
            self.assertEqual(out["hits"],[])
            self.assertNotIn("clarification",out)
            self.assertEqual(m.deepseek.chat.completions.create.call_count,n+1)
            stats = out["agent"]["inference"]
            failed, = [x for x in stats["steps"] if x["status"]=="failed"]
            self.assertEqual(failed["stage"],stage)
            self.assertEqual(stats["failed"],1)
            self.assertEqual(stats["embeddings"],int(n>0))
            if stage=="agent":
                self.assertEqual(stats["steps"][-1]["status"],"skipped")
                self.assertEqual(out["agent"]["tools"][-1]["guard"],"chat_timeout")

    def test_invalid_json_is_rejected_not_billed_again_or_treated_as_a_missing_fact(self):
        bad = complete(HIT)
        bad.choices[0].message.content = "{"+PRIVATE
        m = service(self.runtime,bad)
        out = ask(m,self.i,self.s)
        self.assertEqual(out["decision"]["reason"],"invalid_response")
        self.assertEqual(m.stats()["rejected_stages"],["parse"])
        self.assertEqual(m.stats()["failed"],0)
        self.assertEqual(len(m.calls),1)
        self.assertNotIn(PRIVATE,str(out))

    def test_malformed_decoded_intent_or_status_is_not_source_drift(self):
        for values,stage in (([complete(dict(intent="unknown"))],"parse"),
                             ([self.parse,get_call(),complete({"status":PRIVATE})],"select")):
            m = service(self.runtime,*values)
            out = ask(m,self.i,self.s)
            self.assertEqual(out["decision"]["reason"],"invalid_response")
            self.assertTrue(out["candidate_only"])
            self.assertEqual(m.stats()["rejected_stages"],[stage])
            self.assertNotIn(PRIVATE,str(out))

    def test_invalid_planner_output_still_needs_a_valid_selector_and_checked_source(self):
        m = service(self.runtime,self.parse,response([]),complete(HIT))
        out = ask(m,self.i,self.s)
        self.assertEqual((out["status"],out["citations"][0]["focus"]),("source_only","甲方办理登记。"))
        self.assertEqual(m.stats()["rejected_stages"],["agent"])
        self.assertEqual(out["agent"]["tools"][-1]["guard"],"missing_tool_call")
        m = service(self.runtime,self.parse,response([]),complete(dict(status="found",citations=["E9.8"])))
        out = ask(m,self.i,self.s)
        self.assertEqual((out["status"],out["citations"]),("invalid_evidence",[]))

    def test_async_embedding_cancellation_and_cleanup(self):
        closed = []

        async def slow(**kw):
            try:
                await asyncio.Event().wait()
            finally:
                closed.append("cancelled")

        rt = Runtime(Limits(embedding=0.15))
        with patch("openai.AsyncOpenAI") as client,patch("openai.DefaultAsyncHttpxClient"):
            sdk = client.return_value
            sdk.embeddings.create = AsyncMock(side_effect=slow)
            sdk.close = AsyncMock()
            m = Models(dict(DASHSCOPE_API_KEY=PRIVATE,DASHSCOPE_BASE_URL="https://dashscope.aliyuncs.com"),
                       live=True,budget=Budget(rt,2))
            with self.assertRaisesRegex(ProviderError,"embedding_timeout"):
                m.embed([QUERY])
            self.assertEqual(closed,["cancelled"])
            self.assertEqual(m.stats()["steps"][0]["reason"],"embedding_timeout")
            m.close()
            sdk.close.assert_awaited_once()

    def test_planning_leaves_time_for_select_and_call_limit_is_not_bypassed(self):
        m = service(self.runtime,self.parse,complete(HIT))
        m.budget = Budget(self.runtime,5)
        out = ask(m,self.i,self.s)
        self.assertEqual(out["status"],"source_only")
        self.assertEqual(m.stats()["chat_stages"],["parse","select"])
        skip, = [s for s in m.stats()["steps"] if s["status"]=="skipped"]
        self.assertEqual(skip["reason"],"planner_budget")
        self.assertTrue(all(s.get("limit_ms",0)<=4400 for s in m.stats()["steps"]))
        m = service(self.runtime,httpx.ConnectError(PRIVATE),limit=1)
        with self.assertRaises(ProviderError):
            m.chat("parse","",{})
        self.assertEqual(len(m.calls),1)
        with self.assertRaises(ProviderError):
            m.embed([QUERY])
        self.assertEqual(len(m.calls),1)

    def test_only_one_retry_shares_all_stages_and_records_real_attempts(self):
        m = service(self.runtime,httpx.ConnectError(PRIVATE),self.parse,get_call(),complete(HIT),
                    vectors=[httpx.ConnectTimeout(PRIVATE),embedding()])
        out = ask(m,self.i,self.s)
        self.assertEqual(out["degraded"],"vector_unavailable")
        self.assertEqual(out["status"],"source_only")
        self.assertEqual(m.stats()["failed"],2)
        self.assertEqual(m.stats()["steps"][1]["attempt"],2)
        self.assertEqual(m.client.embeddings.create.call_count,1)
        self.assertEqual(self.runtime.snapshot()["counts"]["retry"],1)
        self.assertEqual(len(m.calls),5)
        self.assertNotIn(PRIVATE,str(out))

    def test_no_retry_of_credentials_unknown_server_or_excessive_wait(self):
        for code,after,expected in ((401,"0",1),(503,"0",1),(429,"90",1),(429,"0",2)):
            error = RuntimeError(PRIVATE)
            error.status_code = code
            error.response = httpx.Response(code,headers={"Retry-After":after})
            m = service(Runtime(),error,self.parse)
            if expected==1:
                with self.assertRaises(ProviderError):
                    m.chat("parse","",{})
            else:
                self.assertEqual(m.chat("parse","",{})["intent"],"lookup")
            self.assertEqual(len(m.calls),expected)
            self.assertNotIn(PRIVATE,str(m.stats()))

    def test_circuit_isolates_dependencies_and_admits_only_one_recovery_probe(self):
        clock = [0.0]
        rt = Runtime(Limits(failures=2,cooldown=10),clock=lambda:clock[0])
        circuit = rt.circuits["chat"]
        late = circuit.enter()
        for _ in range(2):
            model = service(rt,TimeoutError())
            self.assertEqual(ask(model,self.i,self.s)["decision"]["reason"],"chat_timeout")
        circuit.leave(late,failed=False)
        self.assertEqual(circuit.snapshot()["state"],"open")
        m = service(rt)
        self.assertEqual(ask(m,self.i,self.s)["decision"]["reason"],"chat_circuit")
        self.assertEqual(len(m.calls),0)
        self.assertEqual(m.stats()["failed"],0)
        m.embed([QUERY])
        self.assertEqual(m.stats()["embeddings"],1)
        clock[0] += 11
        probe = circuit.enter()
        self.assertIsNotNone(probe)
        self.assertIsNone(circuit.enter())
        circuit.leave(probe,failed=True)
        self.assertIsNone(circuit.enter())
        clock[0] += 11
        out = ask(service(rt,self.parse,get_call(),complete(HIT)),self.i,self.s)
        self.assertEqual(out["status"],"source_only")
        self.assertEqual(circuit.snapshot()["state"],"closed")


class ToolRecovery(unittest.TestCase):
    def setUp(self):
        self.s,self.i = development()

    def test_hybrid_can_use_either_channel_without_bypassing_the_source_check(self):
        for label,backend in (("vector_unavailable","fts5"),("keyword_unavailable","chroma")):
            s,i = development()
            if label.startswith("vector"):
                i.search.side_effect = RuntimeError(PRIVATE)
            else:
                i.keywords.search.side_effect = sqlite3.OperationalError(PRIVATE)
            out = ask(Scripted(HIT),i,s)
            self.assertEqual((out["status"],out["degraded"]),("source_only",label))
            step,read = out["agent"]["tools"]
            self.assertEqual((step["backend"],read["tool"]),(backend,GET))
            self.assertEqual(out["citations"][0]["focus"],"甲方办理登记。")
            self.assertNotIn(PRIVATE,str(out))
            out = ask(Scripted(dict(status="empty",citations=[])),i,s)
            self.assertEqual(out["decision"]["reason"],"index_incomplete")

    def test_no_silent_change_to_vector_experiment_or_fake_empty_result(self):
        self.i.search.side_effect = RuntimeError(PRIVATE)
        out = ask(Scripted(HIT),self.i,self.s,mode="vector")
        self.i.keywords.search.assert_not_called()
        self.assertEqual((out["status"],out["citations"]),("unavailable",[]))
        self.i.keywords.search.side_effect = None
        self.i.keywords.search.return_value = []
        self.assertEqual(ask(Scripted(),self.i,self.s)["decision"]["reason"],"index_incomplete")
        self.i.keywords.search.side_effect = sqlite3.OperationalError(PRIVATE)
        out = ask(Scripted(),self.i,self.s)
        self.assertEqual(out["decision"]["reason"],"index_unavailable")
        self.assertEqual(out["agent"]["tools"][0]["error"],"index_unavailable")
        self.assertFalse(out["citations"] or out["hits"] or out["paths"])

    def test_data_drift_is_never_downgraded_to_an_operational_outage(self):
        self.i.search.side_effect = sg.Invalid(PRIVATE)
        out = ask(Scripted(HIT),self.i,self.s)
        self.assertEqual((out["status"],out["citations"]),("invalid_evidence",[]))
        self.i.search.side_effect = RuntimeError(PRIVATE)
        self.s.base.pieces["a"]["body_sha256"] = "changed"
        out = ask(Scripted(HIT),self.i,self.s)
        self.assertEqual((out["status"],out["citations"]),("invalid_evidence",[]))

    def test_unexpected_dispatch_errors_are_sanitized_and_do_not_become_answers(self):
        for name in ("search_clauses","get_clauses"):
            with patch.object(Toolset,name,side_effect=RuntimeError(PRIVATE)):
                out = ask(Scripted(HIT),self.i,self.s)
            self.assertEqual(out["decision"]["reason"],"tool_error")
            self.assertFalse(out["citations"] or out["paths"] or out["hits"])
            self.assertEqual(out["agent"]["tools"][-1]["error"],"tool_error")
            self.assertNotIn(PRIVATE,str(out))

    def test_read_failure_after_first_row_does_not_grant_partial_results(self):
        t = Toolset(self.s,self.i,{},Scripted(),Question(question=QUERY))
        t.granted.update({"a","b"})
        self.s.clause = Mock(side_effect=[self.s.base.rows["a"],sqlite3.OperationalError(PRIVATE)])
        out = t.invoke(GET,dict(clause_version_ids=["a","b"]))
        self.assertEqual(out["error"],"source_unavailable")
        self.assertFalse(t.read)
        self.assertNotIn(PRIVATE,str(out))

    def test_malformed_tool_payload_is_isolated_before_the_planner_sees_it(self):
        for bad in (None,{},dict(status=PRIVATE),dict(status="ok",hits=PRIVATE)):
            with patch.object(Toolset,"search_clauses",return_value=bad):
                out = ask(Scripted(),self.i,self.s)
            self.assertEqual(out["decision"]["reason"],"tool_error")
            self.assertNotIn(PRIVATE,str(out))
            self.assertFalse(out["hits"] or out["citations"])


if __name__=="__main__":
    unittest.main()
