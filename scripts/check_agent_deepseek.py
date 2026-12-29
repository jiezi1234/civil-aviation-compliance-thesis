"""Provider boundaries and opt-in live API tests with mocked requests. No network needed."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from check_agent_api import response, tool_call
from check_dialogue_api import send, start
from check_dialogue_reports import dev_sources
from qa_dev.agent import GET, LOOKUP
from qa_dev.agent_contract import functions
from qa_dev.agent_tools import Toolset
from qa_dev.api import make_app
from qa_dev.corpus import MODEL, WIDTH
from qa_dev.flow import Question
from qa_dev.provider import CHAT, FLASH, Models, ProviderError, deepseek_key


class ProviderTests(unittest.TestCase):
    def test_separate_clients_and_real_stage_counts(self):
        m = Models({},live=True,provider="deepseek",cache=False)
        m.client,m.deepseek = Mock(),Mock()
        m.client.embeddings.create.return_value = Mock(data=[Mock(index=0,embedding=[.1]*WIDTH)],usage=None)
        m.deepseek.chat.completions.create.side_effect = [
            Mock(choices=[Mock(finish_reason="stop",message=Mock(content='{"intent":"lookup","terms":[]}'))],usage=None),
            response([tool_call('{"mentions":["确认表"]}')])]
        m.embed(["确认表"])
        m.chat("parse","JSON",{})
        m.decide([],functions([LOOKUP]))
        self.assertEqual(m.client.embeddings.create.call_args.kwargs["model"],MODEL)
        self.assertFalse(m.client.chat.completions.create.called or m.deepseek.embeddings.create.called)
        for call in m.deepseek.chat.completions.create.call_args_list:
            self.assertEqual(call.kwargs["model"],FLASH)
            self.assertEqual(call.kwargs["extra_body"],{"thinking":{"type":"disabled"}})
        self.assertEqual(m.stats()["chat_stages"],["parse","agent"])
        self.assertEqual(m.stats()["embeddings"],1)
        m.close()
        m.deepseek.close.assert_called_once()
        m.client.close.assert_called_once()

    def test_provider_keys_are_never_exchanged(self):
        config = {"DEEPSEEK_API_KEY":"private-one","DASHSCOPE_API_KEY":"private-two",
                  "DASHSCOPE_BASE_URL":"https://dashscope.aliyuncs.com/compatible-mode/v1"}
        with patch("openai.OpenAI") as api, patch("openai.AsyncOpenAI") as flash, \
                patch("openai.DefaultAsyncHttpxClient") as transport:
            flash.return_value.close = AsyncMock()
            m = Models(config,live=True,provider="deepseek")
            m._client("agent")
            m._client("embedding")
            one,two = flash.call_args,api.call_args
            self.assertEqual(one.kwargs["api_key"],"private-one")
            self.assertEqual(one.kwargs["base_url"],"https://api.deepseek.com")
            self.assertEqual(one.kwargs["max_retries"],0)
            self.assertFalse(transport.call_args.kwargs["trust_env"])
            self.assertFalse(transport.call_args.kwargs["follow_redirects"])
            self.assertEqual(two.kwargs["api_key"],"private-two")
            self.assertEqual(two.kwargs["base_url"],config["DASHSCOPE_BASE_URL"])
            m.close()
            flash.return_value.close.assert_awaited_once()
        self.assertEqual(Models(config).chat_model,CHAT)

    def test_cancel_slow_flash_without_resending_or_hiding_a_failed_request(self):
        closed = []

        async def slow(**kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                closed.append(True)

        with patch("qa_dev.provider.FLASH_SECONDS",.03), patch("openai.AsyncOpenAI") as flash, \
                patch("openai.DefaultAsyncHttpxClient"):
            service = flash.return_value
            service.chat.completions.create = AsyncMock(side_effect=slow)
            service.close = AsyncMock()
            m = Models({"DEEPSEEK_API_KEY":"test"},live=True,provider="deepseek",cache=False)
            try:
                with self.assertRaisesRegex(ProviderError,"chat_timeout"):
                    m.chat("parse","JSON",{})
                with self.assertRaisesRegex(ProviderError,"chat_timeout"):
                    m.decide([],functions([GET]))
                service.chat.completions.create.assert_awaited_once()
                self.assertEqual(closed,[True])
                self.assertEqual(m.stats()["failed"],1)
            finally:
                m.close()
            service.close.assert_awaited_once()
            self.assertIsNone(m.runner)

    def test_flash_uses_one_loop_for_successive_chat_calls_and_close(self):
        loops = []

        async def reply(**kwargs):
            loops.append(asyncio.get_running_loop())
            return Mock(choices=[Mock(finish_reason="stop",message=Mock(content='{"terms":[]}'))],usage=None)

        with patch("openai.AsyncOpenAI") as flash, patch("openai.DefaultAsyncHttpxClient"):
            service = flash.return_value
            service.chat.completions.create = AsyncMock(side_effect=reply)
            service.close = AsyncMock(side_effect=reply)
            m = Models({"DEEPSEEK_API_KEY":"test"},live=True,provider="deepseek",cache=False)
            try:
                for stage in ["parse","select"]:
                    self.assertEqual(m.chat(stage,"JSON",{}),{"terms":[]})
                self.assertEqual(m.stats()["chat_stages"],["parse","select"])
            finally:
                m.close()
            self.assertEqual(len(loops),3)
            self.assertTrue(all(loop is loops[0] and loop.is_closed() for loop in loops))

    def test_replay_never_contacts_or_reads_online_key(self):
        with TemporaryDirectory() as tmp,patch("qa_dev.provider.deepseek_key") as get_key:
            m = Models({},provider="deepseek",live=False,cache=True,root=Path(tmp))
            with self.assertRaisesRegex(ProviderError,"cache_miss"):
                m.decide([],functions([GET]))
            get_key.assert_not_called()
            self.assertEqual(m.stats()["chat_stages"],[])

    def test_unconfigured_or_failed_key_never_leaks(self):
        with patch.dict("os.environ",{"DEEPSEEK_API_KEY":""}),patch.object(Path,"home",return_value=Path("missing")):
            with self.assertRaisesRegex(ProviderError,"deepseek_unconfigured"):
                deepseek_key({})
        m = Models({},live=True,provider="deepseek")
        m.deepseek = Mock()
        m.deepseek.chat.completions.create.side_effect = RuntimeError("private-token")
        with self.assertRaises(ProviderError) as exc:
            m.chat("parse","JSON",{})
        self.assertNotIn("private-token",str(exc.exception))
        self.assertEqual(m.stats()["failed"],1)
        self.assertEqual(m.stats()["chat_stages"],[])


class RequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = dev_sources()

    def test_entity_name_must_be_in_an_observation(self):
        t = Toolset(self.s,None,{},None,Question(question="哪方要报告？"))
        uid = self.s.unit("channel")
        hit = dict(document_title="示例",article_no="某条",unit_id=uid,snippet="民用航空安全信息报告表")
        t.hits = [hit]*5 + [dict(hit,snippet="未展示的其他材料")]
        t.hits[1] = dict(hit,snippet="上"*105+"被截断名称")
        result = t.invoke(LOOKUP,dict(mentions=["民用航空安全信息报告表"]))
        self.assertNotEqual(result["status"],"invalid_args")
        for word in ["被截断名称","未展示的其他材料","凭空补入"]:
            self.assertEqual(t.invoke(LOOKUP,dict(mentions=[word]))["status"],"invalid_args")

    def test_live_post_no_cache_and_private_followup(self):
        self.s.base.pieces = {}
        application = make_app(self.s.base,None,{},live=True,provider="deepseek",explorer=self.s.explorer)
        with patch("qa_dev.api.Models",wraps=Models) as models,TestClient(application) as http:
            health = http.get("/health").json()
            self.assertEqual(health["chat_model"],FLASH)
            self.assertTrue(health["live_models"])
            for option in ("provider","chat_model","live","api_key"):
                self.assertEqual(http.post("/ask",json={"question":"测试一下",option:"test"}).status_code,422)
            h = start(http)
            reply = send(http,h,0,"发现外来物疑似损伤，能确定报告时限吗？").json()
            args = models.call_args.kwargs
            self.assertEqual((args["provider"],args["live"],args["cache"]),("deepseek",True,False))
            s = send(http,h,1,"E1 原文").json()
            a = s["session"]["history"][-1]["agent"]
            self.assertEqual(a["inference"]["chat_stages"],[])
            self.assertEqual([t["tool"] for t in a["tools"]],[GET])
            self.assertNotIn("api_key",json.dumps(reply).lower())
            http.get("/examples/agent")
            args = models.call_args.kwargs
            self.assertEqual((args["provider"],args["live"],args["cache"]),("dashscope",False,True))


if __name__=="__main__":
    unittest.main()
