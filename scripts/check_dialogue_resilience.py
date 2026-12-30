"""Serve real HTTP turns around controlled faults. No requests leave the process."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from check_agent_decision import HIT, FLIGHT
from check_agent_resilience import QUERY, PRIVATE, complete, development, embedding, get_call
from check_cross_search import FACTS
from check_dialogue_api import send, start
from check_dialogue_reports import dev_sources
from qa_dev.api import make_app
from qa_dev.cross_store import Offline
from qa_dev.dialogue import transition
from qa_dev.provider import Models
from qa_dev.resilience import Limits, Runtime
from qa_dev.sessions import Sessions


ORIGINAL = "请给出《归档规则》第一条原文"
PARSE = complete(dict(intent="lookup",terms=[]))


def app(sources,index,limits=Limits(),path=":memory:"):
    catalog = SimpleNamespace(release="test",members=set(),outgoing={},describe=lambda:dict(starts=0,edges=0))
    return make_app(sources.base,index,{},live=True,provider="deepseek",explorer=SimpleNamespace(catalog=catalog),
                    limits=limits,session_path=path,reader=lambda *a:[])


def snapshot(http,key):
    r = http.get("/sessions/current",headers=key)
    r.raise_for_status()
    return r.json()


class DialogueRecovery(unittest.TestCase):
    def setUp(self):
        self.sources,self.index = development()
        self.sdk = Mock()
        self.sdk.embeddings.create.side_effect = lambda **_:embedding()
        self.create = self.sdk.chat.completions.create
        self.enterContext(patch.object(Models,"_client",return_value=self.sdk))

    def client(self,**opts):
        return self.enterContext(TestClient(app(self.sources,self.index,**opts)))

    def test_timeout_history_survives_restart_manual_retry_and_source_only_view(self):
        path = Path(self.enterContext(TemporaryDirectory()))/"session.db"
        self.create.side_effect = [PARSE,get_call(),TimeoutError(PRIVATE),PARSE,get_call(),complete(HIT)]
        with TestClient(app(self.sources,self.index,path=path)) as http:
            key = start(http)
            send(http,key,0,FLIGHT).raise_for_status()
            out = send(http,key,1,"事后报告").json()
            turn = out["session"]["history"][-1]
            self.assertEqual(turn["decision"]["reason"],"chat_timeout")
            self.assertTrue(turn["candidate_only"])
            self.assertEqual(turn["agent"]["inference"]["steps"][-1]["stage"],"select")
            self.assertNotIn(PRIVATE,str(out))
            self.assertNotIn("messages",str(turn["agent"]))
            self.assertTrue(out["session"]["context"]["retry_query"])
            before = self.create.call_args_list[0].kwargs["messages"]
        http = self.client(path=path)
        self.assertIn("事后报告",before[-1]["content"])
        candidate = send(http,key,2,"E1中谁办理登记？").json()
        self.assertTrue(candidate["reply"]["candidate_only"])
        self.assertEqual(self.create.call_count,3)
        out = send(http,key,3,"重试本题").json()
        self.assertEqual(out["reply"]["status"],"source_only")
        self.assertEqual(before,self.create.call_args_list[3].kwargs["messages"])
        self.assertEqual(self.create.call_count,6)
        self.assertNotIn("retry_query",out["session"]["context"])
        self.assertEqual(send(http,key,3,"重试本题").status_code,409)
        self.assertEqual(self.create.call_count,6)
        self.assertEqual(http.get("/sessions/turns/2/sources/E1",headers=key).status_code,200)

    def test_tool_outage_with_no_candidate_drops_old_handles_and_retries_original_query(self):
        http = self.client()
        key = start(http)
        self.create.side_effect = [PARSE,PARSE,get_call(),complete(HIT)]
        send(http,key,0,ORIGINAL).raise_for_status()
        with patch.object(self.index,"retrieve",side_effect=RuntimeError(PRIVATE)):
            failed = send(http,key,1,QUERY,action="new").json()
        self.assertEqual(failed["reply"]["decision"]["reason"],"tool_error")
        self.assertFalse(failed["session"]["context"].get("refs"))
        self.assertTrue(failed["session"]["context"]["retry_query"])
        event, = failed["session"]["history"][-1]["agent"]["tools"]
        self.assertEqual(event["error"],"tool_error")
        self.assertNotIn(PRIVATE,str(failed))
        recovered = send(http,key,2,"重试本题").json()
        self.assertEqual(recovered["reply"]["status"],"source_only")
        self.assertEqual(recovered["session"]["context"]["root"],QUERY)
        self.assertEqual(http.get("/sessions/turns/1/sources/E1",headers=key).status_code,200)

    def test_no_circuit_charge_and_exact_article_still_local(self):
        http = self.client(limits=Limits(failures=1))
        key = start(http)
        self.create.side_effect = TimeoutError(PRIVATE)
        send(http,key,0,QUERY).raise_for_status()
        short = send(http,key,1,"重试本题").json()
        self.assertEqual(short["reply"]["decision"]["reason"],"chat_circuit")
        self.assertTrue(short["reply"]["candidate_only"])
        self.assertEqual(short["reply"]["agent"]["inference"]["steps"][0]["status"],"skipped")
        self.assertEqual(self.create.call_count,1)
        self.sdk.embeddings.create.assert_not_called()
        query = send(http,key,2,ORIGINAL,action="new").json()
        self.assertEqual(query["reply"]["status"],"source_only")
        self.assertFalse(query["session"]["context"].get("retry_query"))
        self.assertEqual(self.create.call_count,1)
        health = http.get("/health/runtime")
        self.assertEqual(health.json()["circuits"]["chat"]["state"],"open")
        self.assertEqual(health.json()["circuits"]["embedding"]["state"],"closed")
        self.assertEqual(health.headers["cache-control"],"no-store")
        for s in (QUERY,PRIVATE,key["Authorization"].split()[1],"messages","request_id"):
            self.assertNotIn(s,health.text)

    def test_service_exception_never_commits_a_partial_turn_or_loses_the_active_refinement(self):
        http = self.client()
        key = start(http)
        send(http,key,0,FLIGHT).raise_for_status()
        with patch("qa_dev.api.ask",side_effect=RuntimeError(PRIVATE)):
            failed = send(http,key,1,"事后报告").json()
            direct = http.post("/ask",json={"question":QUERY}).json()
        for reply in (failed["reply"],direct):
            self.assertEqual(reply["decision"]["reason"],"service_error")
            self.assertNotIn(PRIVATE,str(reply))
            self.assertFalse(reply["citations"] or reply["paths"])
        self.assertTrue(failed["session"]["context"]["retry_turn"])
        self.create.side_effect = [PARSE,get_call(),complete(HIT)]
        after = send(http,key,2,"重试本题").json()
        self.assertEqual(after["reply"]["status"],"source_only")
        self.assertIn("事后报告",self.create.call_args_list[0].kwargs["messages"][-1]["content"])
        self.assertNotIn("retry_turn",after["session"]["context"])

    def test_store_busy_does_not_commit_twice_and_is_recoverable(self):
        http = self.client()
        key = start(http)
        with patch.object(Sessions,"advance",side_effect=sqlite3.OperationalError(PRIVATE)):
            result = send(http,key,0,FLIGHT)
        self.assertEqual(result.status_code,503)
        self.assertNotIn(PRIVATE,result.text)
        self.assertEqual(snapshot(http,key)["revision"],0)
        self.assertEqual(send(http,key,0,FLIGHT).json()["session"]["revision"],1)
        self.assertEqual(send(http,key,0,FLIGHT).status_code,409)

    def test_cleanup_exception_does_not_erase_a_verified_answer(self):
        http = self.client()
        with patch.object(Models,"close",side_effect=RuntimeError(PRIVATE)):
            out = send(http,start(http),0,ORIGINAL).json()
        self.assertEqual(out["reply"]["status"],"source_only")
        self.assertNotIn(PRIVATE,str(out))
        self.assertEqual(http.get("/health/runtime").json()["counts"]["cleanup_error"],1)

    def test_graph_required_case_keeps_submitted_facts_and_retries_the_actual_graph(self):
        src = dev_sources()
        src.base.pieces = {}
        src.explorer.reader.failure = Offline()
        issue = "外来物损伤航空器的报告时限？"
        with TestClient(make_app(src.base,None,{},explorer=src.explorer)) as http:
            key = start(http)
            out = send(http,key,0,issue,facts=FACTS).json()
            self.assertEqual(out["reply"]["status"],"graph_unavailable")
            self.assertFalse(out["reply"]["paths"] or out["reply"]["citations"])
            self.assertEqual(out["session"]["context"]["retry_turn"]["facts"],FACTS)
            src.explorer.reader.failure = None
            out = send(http,key,1,"重试本题").json()
            self.assertEqual(out["reply"]["status"],"source_only")
            self.assertEqual(out["session"]["context"]["facts"],FACTS)
            self.assertNotIn("retry_turn",out["session"]["context"])
            self.assertTrue(out["reply"]["paths"] and src.explorer.reader.calls)


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.sources,self.index = development()
        self.started,self.finish = Event(),Event()
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=3))
        self.addCleanup(self.finish.set)
        self.sdk = self.enterContext(patch.object(Models,"_client",side_effect=AssertionError("must stay local")))

    def slow(self,*args,**kwargs):
        self.started.set()
        if not self.finish.wait(5):
            raise RuntimeError("test worker was not released")
        return transition(*args,**kwargs)

    def test_a_distinct_session_can_read_during_a_turn_reset_wins_and_busy_is_not_replayed(self):
        with TestClient(app(self.sources,self.index)) as http:
            a,b,c = [start(http) for _ in range(3)]
            both = Event()

            def block(*args,**kwargs):
                if self.started.is_set():
                    both.set()
                return self.slow(*args,**kwargs)

            with patch("qa_dev.dialogue_api.transition",side_effect=block):
                one = self.pool.submit(send,http,a,0,FLIGHT)
                self.assertTrue(self.started.wait(2))
                busy = send(http,a,0,FLIGHT)
                self.assertEqual(busy.status_code,429)
                self.assertEqual(busy.headers["retry-after"],"2")
                other = self.pool.submit(send,http,b,0,FLIGHT)
                self.assertTrue(both.wait(2))
                self.assertEqual(send(http,c,0,FLIGHT).status_code,429)
                self.assertEqual(http.get("/health/runtime").json()["active"],2)
                self.assertEqual(http.get("/health").status_code,200)
                self.assertFalse(snapshot(http,a)["history"])
                self.assertEqual(http.post("/sessions/reset",headers=a,json={"revision":0}).status_code,200)
                self.finish.set()
                self.assertEqual(one.result(3).status_code,409)
                self.assertEqual(other.result(3).status_code,200)
            self.assertFalse(snapshot(http,a)["history"])
            self.assertEqual(snapshot(http,b)["revision"],1)
            self.assertEqual(snapshot(http,c)["revision"],0)
            self.assertEqual(http.get("/health/runtime").json()["active"],0)
            self.sdk.assert_not_called()

    def test_wall_deadline_detaches_blocked_worker_late_result_cannot_overwrite_a_new_turn(self):
        limits = Limits(turn=.2,capacity=2)
        with TestClient(app(self.sources,self.index,limits)) as http:
            key = start(http)
            with patch("qa_dev.dialogue_api.transition",side_effect=self.slow):
                t = monotonic()
                out = send(http,key,0,FLIGHT).json()
                self.assertLess(monotonic()-t,2)
            self.assertTrue(self.started.is_set())
            self.assertEqual(out["reply"]["decision"]["reason"],"turn_timeout")
            self.assertEqual(out["session"]["context"]["retry_turn"]["message"],FLIGHT)
            stats = http.get("/health/runtime").json()
            self.assertEqual((stats["active"],stats["detached"]),(1,1))
            newer = send(http,key,1,"航班延误怎么办",action="new").json()["session"]
            self.assertNotIn("retry_turn",newer["context"])
            self.finish.set()
            end = monotonic()+2
            while http.get("/health/runtime").json()["active"]:
                self.assertLess(monotonic(),end)
            self.assertEqual(snapshot(http,key),newer)
            self.assertEqual(newer["revision"],2)
            self.sdk.assert_not_called()

    def test_hung_tool_is_cut_off_before_total_deadline_and_keeps_one_slot_until_exit(self):
        limits = Limits(turn=5,search=.15,capacity=1)
        with TestClient(app(self.sources,self.index,limits)) as http:
            key = start(http)
            def block(*args,**kwargs):
                self.started.set()
                self.finish.wait(4)
                return [],{}
            with patch.object(self.index,"retrieve",side_effect=block):
                t = monotonic()
                data = send(http,key,0,ORIGINAL).json()
                self.assertLess(monotonic()-t,2)
                self.assertTrue(self.started.is_set())
                self.assertEqual(data["reply"]["decision"]["reason"],"tool_timeout")
                self.assertEqual(data["session"]["history"][-1]["interrupted_tool"],"search_clauses")
                self.assertGreaterEqual(data["session"]["history"][-1]["interrupted_ms"],140)
                self.assertNotIn("图查询",data["reply"]["answer"])
                self.assertEqual(http.get("/health/runtime").json()["detached"],1)
                self.assertFalse(http.get("/health/runtime").json()["accepting"])
                self.assertEqual(send(http,key,1,ORIGINAL).status_code,429)
                self.finish.set()
                end = monotonic()+2
                while http.get("/health/runtime").json()["active"]:
                    self.assertLess(monotonic(),end)
            self.assertEqual(snapshot(http,key),data["session"])
            restored = send(http,key,1,"重试本题").json()
            self.assertEqual(restored["reply"]["status"],"source_only")
            self.assertEqual(restored["session"]["revision"],2)

    def test_cancelled_budget_prevents_late_model_use_and_counts_detached_until_return(self):
        runtime = Runtime(Limits(turn=.05,capacity=1))
        with runtime.admit() as budget:
            def blocked():
                self.finish.wait(3)
                budget.check()
                return "should not happen"
            with self.assertRaises(TimeoutError):
                budget.execute(blocked)
        self.assertEqual(runtime.snapshot()["detached"],1)
        self.finish.set()
        with self.assertRaises(TimeoutError):
            budget.future.result(timeout=1)


if __name__=="__main__":
    unittest.main()
