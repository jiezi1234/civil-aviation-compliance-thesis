"""Local conversation, mixed requests and resumable business state across all entry points."""
from copy import deepcopy
from unittest.mock import Mock, patch
import unittest

from fastapi.testclient import TestClient
from pydantic import ValidationError

from check_dialogue_api import app, send, start
from check_dialogue_reports import dev_sources
from check_dialogue_routing import ROOT
from qa_dev import conversation, dialogue, references
from qa_dev.demo import QUESTIONS
from qa_dev.facts import Turn
from qa_dev.flow import Question, run_scoped

GROUPS = {
    "greeting": ("hi", " Hi！", "ＨＩ", "hello!", "hi there", "hey", "👋", "👋🏻", "你好", "您好！",
                 "嗨", "哈喽", "早", "早上好呀", "HELLO 👋", "你好啊～", "嗨，你好！", "Hello你好"),
    "presence": ("在吗", "你在吗？", "有人吗", "在不在", "在么", "hi, are you there?", "您好！在吗"),
    "help": ("你是谁？", "你能做什么", "我可以问什么？", "你好，你能帮我干什么？", "你能查哪些问题",
             "你有哪些功能？", "我该怎么提问", "您能介绍一下自己吗", "你好，请问，你是谁呀？",
             "你好，可以帮我查一下吗？", "你好，我想咨询一下", "help", "what can you do?", "can you help me?",
             "你是谁？你能做什么？","有什么功能？","你是干啥的","你的功能是什么","嗨，你能干嘛",
             "想请教一下", "你好！你能干啥？","你可以帮我做些什么？谢谢！"),
    "thanks": ("谢谢！", "谢谢你", "多谢啦", "辛苦了", "感谢你的帮助", "thanks a lot", "thanks", "thank you!", "🙏"),
    "farewell": ("再见", "谢谢，拜拜", "晚安", "Bye!", "goodbye"),
}
FILING = "《公共航空危险品运输地面服务代理人备案管理办法》第十四条追溯两跳，关注备案材料"


class Intents(unittest.TestCase):
    def test_supported_conversation(self):
        for kind,words in GROUPS.items():
            for text in words:
                with self.subTest(text=text):
                    self.assertEqual(conversation.interpret(text)[0],kind)
                    self.assertEqual(Question(question=text).question,text.strip())

    def test_other_one_character_questions_still_invalid(self):
        for value in ("", " ", "?", "是", "1", "A", "条", "x"*501):
            with self.assertRaises(ValidationError):
                Question(question=value)

    def test_not_a_greeting(self):
        for text in ("HI123 航班延误", "HI 123 航班延误", "high", "high altitude", "HI-123",
                     "还在吗？请说说托运行李", "《你好》第三条", "航班延误可以获得什么帮助？",
                     "如何使用登机口设备", "你可以帮我查航班延误吗", "请问E1原文", "如何做面包",
                     "是", "否", "第二个", "好", "已确认", "在境外", "继续追一跳", "下一组路径", "重试本题"):
            with self.subTest(text=text):
                self.assertEqual(conversation.interpret(text),(None,text))

    def test_archived_requests_never_become_small_talk(self):
        from qa_eval.protocol import ARCHIVE, load, schedule
        from qa_eval.link_regression import MIXED, REPORT
        from qa_eval.scope_regression import questions
        tasks = (schedule(load(ARCHIVE/'cases.json')) + questions('transfer')
                 + load(REPORT/'questions.json')['tasks'] + load(REPORT/'probe.json')['questions'])
        messages = {m for task in tasks for m in task['messages']}
        messages.update(MIXED)
        messages.update(row['question'] for row in QUESTIONS.values())
        for message in sorted(messages):
            self.assertEqual(conversation.interpret(message),(None,message))

    def test_only_strip_edge_courtesies(self):
        for text,expected in {
            "你好，你是谁？能查哪条规定？":"你是谁？能查哪条规定？",
            "嗨，"+FILING:FILING, "Hi ! E1 原文":"E1 原文",
            "您好，已确认吗？谢谢":"已确认吗？", "你好请问《甲》第二条":"请问《甲》第二条",
            "谢谢，第二个":"第二个", "你好！外来物损伤已确认。":"外来物损伤已确认。",
            "Hello, "+QUESTIONS["outside"]["question"]:QUESTIONS["outside"]["question"],
            "你好！你能做什么，旅客能得到哪些服务？":"你能做什么，旅客能得到哪些服务？",
            "谢谢，继续追一跳":"继续追一跳", "最晚什么时候到机场，谢谢！":"最晚什么时候到机场",
        }.items():
            with self.subTest(text=text):
                self.assertEqual(conversation.interpret(text),(None,expected))


class State(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = dev_sources()

    def say(self,previous,text,**options):
        turn = Turn(revision=5,message=text,**options)
        return dialogue.transition(self.sources,previous,turn,self.run_query)

    def setUp(self):
        self.run_query = Mock(side_effect=AssertionError("unexpected business lookup"))

    def test_pending_question_retry_and_waiting_number_are_untouched(self):
        for frame in ({"retry_turn":{"message":"E3 原文","action":"source"}},
                      {"root":"未完成","retry_query":True},
                      {"root":"记录","waiting_question":"那由谁负责？","refs":[{"ref":"E2"}]},
                      {"clarification":{"slot":"event","options":["甲","乙"],"question":"哪种情况？"}}):
            old = deepcopy(frame)
            for msg in ("hi","在吗","谢谢","你能干什么","bye"):
                frame,reply = self.say(frame,msg)
                self.assertEqual(frame,old)
                self.assertEqual(reply["decision"]["action"],"conversation")
                self.assertFalse(reply["citations"] or reply["paths"])
        self.run_query.assert_not_called()

    def test_retry_still_runs_the_original_request(self):
        prev,_ = self.say({"retry_turn":{"message":"审批时限"}},"你好")
        self.run_query.side_effect = None
        self.run_query.return_value = references.result("empty","测试")
        self.say(prev,"重试本题")
        self.assertEqual(self.run_query.call_args.args[0].question,"审批时限")

    def test_only_explicit_new_topic_resets_state(self):
        context = {"root":"原问题","topic":"query","refs":[]}
        for text,action in (("hi","followup"),("hi","new"),("换个话题，hello","auto")):
            out,r = self.say(context,text,action=action)
            self.assertEqual(out,context if action=="followup" else {})
            self.assertEqual(r["status"],"conversation")

    def test_model_and_tools_not_called_even_in_vector_mode(self):
        for mode in ("hybrid","vector"):
            model,index,reader = Mock(),Mock(),Mock()
            q = Question(question="Hi",mode=mode)
            result = run_scoped(self.sources,q,index=index,models=model,reader=reader)
            self.assertEqual(result["intent"],"conversation")
            self.assertFalse(result["agent"]["tools"] or result["trace"] or result["hits"])
            self.assertFalse(model.method_calls or index.method_calls or reader.mock_calls)

    def test_facts_and_explicit_references_win(self):
        context,_ = self.say({},ROOT)
        a,r = self.say(context,"hi",facts={"confirmed":True})
        self.assertNotEqual(r["status"],"conversation")
        self.assertTrue(a["facts"]["confirmed"])
        for args in (dict(action="source",ref="E1"),dict(ref="E1")):
            _,item = self.say(context,"你好",**args)
            self.assertNotEqual(item["status"],"conversation")

    def test_courtesy_before_an_event_or_fact_cannot_reset_the_case(self):
        ctx,_ = self.say({},"您好，"+ROOT)
        self.assertEqual(ctx["root"],ROOT)
        ctx,_ = self.say(ctx,"谢谢，已确认损伤，符合报告标准。")
        self.assertEqual(ctx["pending"],["emergency"])
        keep,out = self.say(ctx,"hi")
        self.assertEqual(keep,ctx)
        self.assertIn("补充",out["answer"])
        ctx,_ = self.say(keep,"是")
        ctx,_ = self.say(ctx,"谢谢")
        ctx,r = self.say(ctx,"否")
        self.assertEqual(r["status"],"source_only")
        self.assertTrue(ctx["facts"]["emergency"])
        self.assertFalse(ctx["facts"]["is_atc"])


class HTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = cls.enterClassContext(TestClient(app()))

    def setUp(self):
        self.h = start(self.http)
        self.addCleanup(self.http.delete,"/sessions/current",headers=self.h)

    def turn(self,n,msg,**opts):
        r = send(self.http,self.h,n,msg,**opts)
        r.raise_for_status()
        data = r.json()
        self.assertEqual(data["session"]["history"][-1]["message"],msg.strip())
        return data["session"],data["reply"]

    def test_question_and_session_agree_on_pure_social_turns(self):
        with patch("qa_dev.provider.Models.chat",side_effect=AssertionError), \
             patch("qa_dev.provider.Models.embed",side_effect=AssertionError), \
             patch("qa_dev.provider.Models.decide",side_effect=AssertionError), \
             patch("qa_dev.agent_tools.Toolset.invoke",side_effect=AssertionError):
            for n,q in enumerate(word for words in GROUPS.values() for word in words):
                single = self.http.post("/ask",json={"question":q})
                self.assertEqual(single.status_code,200)
                s,reply = self.turn(n,q)
                self.assertEqual(s["context"],{})
                self.assertEqual(s["revision"],n+1)
                for item in (single.json(),reply,s["history"][-1]):
                    self.assertEqual(item["status"],"conversation")
                    self.assertEqual(item["model_mode"],"local")
                    self.assertEqual(item["answer"],reply["answer"])
                    self.assertNotIn("超出",item["answer"])
                    self.assertFalse(item["citations"] or item["paths"] or item.get("agent",{}).get("tools"))
        self.assertEqual(send(self.http,self.h,0,"hi").status_code,409)

    def test_chain_then_greeting_reload_and_reference(self):
        s,r = self.turn(0,"Hello，"+FILING)
        self.assertEqual(r["route"],"cross")
        self.assertEqual(s["context"]["root"],FILING)
        s1,_ = self.turn(1,"谢谢")
        self.assertEqual(s["context"],s1["context"])
        current = self.http.get("/sessions/current",headers=self.h).json()
        self.assertEqual(current,s1)
        _,again = self.turn(2,"你好，E1 原文")
        self.assertEqual(again["citations"][0]["unit_id"],r["citations"][0]["unit_id"])
        self.assertEqual(self.http.get("/sessions/turns/2/sources/E1",headers=self.h).status_code,404)
