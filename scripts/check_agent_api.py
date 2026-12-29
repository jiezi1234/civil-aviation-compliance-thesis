"""Model protocol and real replay tests. These tests never need a paid model request."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from check_dialogue_api import app, start, send
from qa_dev.agent import SEARCH, LOOKUP, FIND, GET
from qa_dev.agent_contract import functions
from qa_dev.demo import AGENT_CASE
from qa_dev.provider import Models, ProviderError


def tool_call(args):
    fn = SimpleNamespace(name=LOOKUP,arguments=args)
    return SimpleNamespace(type="function",function=fn)


def response(calls,reason="tool_calls"):
    msg = SimpleNamespace(tool_calls=calls,content="不能进入回答的自由文本")
    return SimpleNamespace(choices=[SimpleNamespace(message=msg,finish_reason=reason)],usage=None)


class FunctionCalling(unittest.TestCase):
    def model(self):
        client = Models({},live=True,cache=False,limit=1)
        client.client = Mock()
        return client

    def test_function_call_is_not_a_text_completion(self):
        client = self.model()
        chat = client.client.chat.completions.create
        chat.return_value = response([tool_call('{"mentions":["确认表"]}')])
        allowed = functions([LOOKUP])
        value = client.decide([],allowed)
        self.assertEqual(value,dict(name=LOOKUP,arguments=dict(mentions=["确认表"])))
        self.assertEqual(chat.call_args.kwargs["tools"],allowed)
        self.assertEqual(chat.call_args.kwargs["tool_choice"],"auto")
        with self.assertRaisesRegex(ProviderError,"call_limit"):
            client.decide([],allowed)
        self.assertEqual(chat.call_count,1)

    def test_multiple_calls_and_text_are_not_actions(self):
        call = tool_call("{}")
        for result in (response([]),response([call,call]),response([call],"length"),
                       response([tool_call("[]")]),response([tool_call("{invalid")]),
                       response([tool_call("x"*5000)])):
            with self.subTest(result=result):
                client = self.model()
                client.client.chat.completions.create.return_value = result
                with self.assertRaises(ProviderError):
                    client.decide([],functions([LOOKUP]))

    def test_offline_never_requests_and_private_queries_not_written(self):
        with TemporaryDirectory() as root:
            offline = Models({},root=Path(root),live=False,cache=True)
            with self.assertRaisesRegex(ProviderError,"cache_miss"):
                offline.decide([],functions([FIND]))
            self.assertIsNone(offline.client)
            client = self.model()
            client.root = Path(root)/"responses"
            client.client.chat.completions.create.return_value = response([tool_call("{}")])
            client.decide([dict(role="user",content="private")],functions([LOOKUP]))
            self.assertEqual(list(Path(root).iterdir()),[])


class HTTPContracts(unittest.TestCase):
    def test_read_only_schemas_no_external_execution(self):
        with TestClient(app()) as http:
            schema = http.get("/agent/tools").json()
            names = [x["function"]["name"] for x in schema["tools"]]
            self.assertEqual(set(names),{LOOKUP,SEARCH,FIND,GET})
            self.assertEqual(names,http.get("/health").json()["agent"]["tools"])
            self.assertTrue(schema["read_only"])
            self.assertEqual(http.post("/agent/tools",json={"name":FIND}).status_code,405)
            for extra in ("tools","as_of","release_id","request_id","live","cypher"):
                self.assertEqual(http.post("/ask",json={"question":"测试一下",extra:"bad"}).status_code,422)

    def test_history_keeps_only_safe_tool_stats(self):
        with TestClient(app()) as http:
            h = start(http)
            result = send(http,h,0,AGENT_CASE).json()
            r = result["reply"]
            first = result["session"]["history"][0]
            a = first["agent"]
            self.assertEqual(a["as_of"],result["session"]["as_of"])
            self.assertEqual(a["release_id"],result["session"]["release_id"])
            self.assertEqual(a["request_id"],r["agent"]["request_id"])
            self.assertEqual(a["mode"],"policy")
            self.assertEqual([e["tool"] for e in a["tools"]],[SEARCH,LOOKUP,FIND,FIND,GET])
            dump = json.dumps(a)
            for key in ("messages","arguments","snippet","hits","prompt","system","token","settings","facts"):
                self.assertNotIn('"'+key+'"',dump)
            self.assertNotIn(h["Authorization"].split()[1],str(result))
            saved = http.get("/sessions/current",headers=h).json()
            self.assertEqual(saved["history"][0]["agent"],a)
            second = send(http,h,1,"E3 原文").json()["reply"]["agent"]
            self.assertEqual([e["tool"] for e in second["tools"]],[GET])
            self.assertNotEqual(a["request_id"],second["request_id"])

    def test_partial_answer_and_context_resume(self):
        with TestClient(app()) as http:
            h = start(http)
            q = AGENT_CASE.replace("空管单位不是事发相关单位。","")
            first = send(http,h,0,q).json()
            self.assertEqual(first["reply"]["missing"],["is_atc"])
            self.assertEqual(first["reply"]["agent"]["graph_hops"],1)
            self.assertNotIn("path_keys",first["session"]["context"])
            self.assertEqual(len(first["reply"]["citations"]),3)
            second = send(http,h,1,"否").json()
            self.assertEqual(second["reply"]["agent"]["graph_hops"],2)
            self.assertIn("12小时",second["reply"]["answer"])
            self.assertEqual(len(second["reply"]["citations"]),5)


@unittest.skipUnless(os.getenv("CAAC_QA_INTEGRATION")=="1","requires Chroma, Neo4j and public replay")
class Integration(unittest.TestCase):
    def test_actual_graph_is_read_again_for_cached_decisions(self):
        from dotenv import dotenv_values
        from qa_dev.api import make_app
        from qa_dev.corpus import Corpus
        from qa_dev.retrieval import Index
        from qa_dev.cross_route import live
        from qa_dev.cross_store import Offline
        import caac_source_graph as sg

        c = Corpus()
        index = Index(c)
        index.open()
        config = dotenv_values(sg.ROOT/".env")
        explorer = live(config)
        with patch("openai.OpenAI",side_effect=AssertionError("unexpected external request")), \
                TestClient(make_app(c,index,config,explorer=explorer)) as http:
            result = http.get("/examples/agent").json()
            agent = result["agent"]
            self.assertEqual(agent["mode"],"replay")
            self.assertEqual(agent["graph_hops"],2)
            self.assertTrue(any(e["tool"]==FIND and e["backend"]=="neo4j" and e["by"]=="replay"
                                for e in agent["tools"]))
            self.assertEqual(agent["tools"][-1]["proofs"],8)
            self.assertEqual(agent["tools"][0]["backend"],"chroma")
            self.assertEqual(result["status"],"source_only")
            self.assertEqual(result["release_id"],http.get("/health").json()["dialogue_release"])
            for step in result["paths"][0]["steps"]:
                for p in step["evidence"]:
                    c = result["sources"][p["ref"]]
                    a,b,text = p["span"]
                    self.assertEqual(c["span"][2][a:b],text)
            with patch.object(explorer.reader,"open",side_effect=Offline()):
                reply = http.get("/examples/agent").json()
                self.assertEqual(reply["status"],"graph_unavailable")
                self.assertFalse(reply["paths"] or reply["citations"])
                self.assertNotIn("12小时",str(reply))


if __name__=="__main__":
    unittest.main()
