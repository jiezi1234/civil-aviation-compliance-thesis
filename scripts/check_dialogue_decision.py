"""Session and API regressions for clarifying a goal without guessing a user fact."""
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from check_agent_decision import CHOICE, FLIGHT, HIT, Scripted, fixture
from qa_dev.cross_index import article
from check_dialogue_api import start, send
from qa_dev import clarification, dialogue
from qa_dev.api import make_app
from qa_dev.facts import Turn
from qa_dev.flow import run_scoped
from qa_dev.provider import ProviderError


class Refinements(unittest.TestCase):
    def setUp(self):
        self.ctx, self.n = {}, 0
        self.sources, self.index = fixture()
        self.calls = []
        self.model = Scripted(*[HIT]*6)

    def run_agent(self, q, **kwargs):
        self.calls.append(q)
        return run_scoped(self.sources,q,models=self.model,index=self.index,reader=lambda *args:[],**kwargs)

    def say(self, text, **kwargs):
        self.ctx,out = dialogue.transition(self.sources,self.ctx,Turn(revision=self.n,message=text,**kwargs),
                                           self.run_agent,agent=self.run_agent)
        self.n += 1
        return out

    def test_remember_the_goal_not_the_entire_thread(self):
        self.say("登记由谁办理？")
        question = self.say(FLIGHT)
        self.assertFalse(self.ctx["refs"])
        self.assertEqual(question["clarification"]["options"],["机组处置","事后报告","旅客应对"])
        self.assertEqual(self.say("是")["status"],"clarify")
        self.assertEqual(self.say("第九个")["status"],"clarify")
        self.assertEqual(len(self.calls),2)
        answer = self.say("第二个")
        self.assertEqual(answer["action"],"refine")
        self.assertEqual(self.ctx["root"],FLIGHT)
        self.assertEqual(self.ctx["refinements"],[dict(slot="purpose",value="事后报告",turn=5)])
        self.assertNotIn("clarification",self.ctx)
        query = self.calls[-1].question
        self.assertIn(FLIGHT,query)
        self.assertIn("事后报告",query)
        self.assertNotIn("登记",query)
        self.assertNotIn("第九个",query)
        self.assertFalse(self.calls[-1].facts)

    def test_explicit_title_and_ordinal_work_as_replies(self):
        for reply in ("归档规则","《归档规则》","我想查的是《归档规则》","我想查的是归档规则"):
            with self.subTest(reply=reply):
                self.say("第一条说了什么？",action="new")
                out = self.say(reply)
                self.assertEqual(out["action"],"refine")
                self.assertEqual(out["citations"][0]["unit_id"],"c")
                self.assertEqual(self.calls[-1].question,"《归档规则》第一条说了什么？")
        self.say("第一条说了什么？",action="new")
        item = self.ctx["clarification"]["options"][0]
        self.say("选第一个")
        self.assertTrue(self.calls[-1].question.startswith(item))

    def test_only_the_chosen_direction_survives_a_correction(self):
        self.say(FLIGHT)
        self.say("机组处置")
        self.assertEqual(self.say("那旅客呢？")["action"],"refine")
        self.assertIn("旅客应对",self.calls[-1].question)
        self.assertNotIn("机组处置",self.calls[-1].question)
        self.assertEqual(len(self.ctx["refinements"]),1)
        self.say(FLIGHT,action="new")
        self.say("不是机组，是旅客")
        self.assertEqual(self.ctx["refinements"][0]["value"],"旅客应对")

    def test_full_sentence_and_two_facets_not_forced_to_one_option(self):
        self.say(FLIGHT)
        self.say("我想查发动机失效时机长的着陆和报告规定")
        self.assertIn("着陆和报告",self.calls[-1].question)
        self.assertIn("发动机失效",self.calls[-1].question)

    def test_pending_scope_is_abandoned_for_an_independent_question(self):
        for query, action in [("航班延误怎么办","auto"),("另一个问题，行李延误怎么办","auto"),
                              ("旅客应对","new"),("《归档规则》第一条","auto")]:
            with self.subTest(query=query):
                self.say(FLIGHT,action="new")
                out = self.say(query,action=action)
                self.assertEqual(out["action"],"new")
                self.assertNotIn("发动机",self.calls[-1].question)

    def test_unknown_or_unavailable_does_not_invent_a_condition(self):
        self.say(FLIGHT)
        missing = self.say("不清楚")
        self.assertEqual(missing["decision"]["reason"],"unresolved_scope")
        self.assertFalse(self.ctx.get("facts") or self.ctx.get("clarification") or self.ctx.get("refs"))
        self.assertEqual(len(self.calls),1)
        self.say(FLIGHT,action="new")
        self.model = Scripted(ProviderError("timeout"),HIT)
        self.assertEqual(self.say("机组处置")["decision"]["action"],"error")
        self.assertIn("clarification",self.ctx)
        self.assertEqual(self.say("机组处置")["status"],"source_only")
        self.assertEqual(len(self.ctx["refinements"]),1)

    def test_cannot_keep_asking_the_same_question(self):
        options = CHOICE | dict(slot="purpose")
        self.model = Scripted(options)
        self.say(FLIGHT)
        out = self.say("第一种")
        self.assertEqual(out["decision"]["action"],"insufficient_evidence")
        self.assertEqual(out["agent"]["stop"],"empty")
        self.assertFalse(self.ctx.get("clarification") or out.get("sources") or out.get("citations"))

    def test_retry_preserves_only_explicit_choices_after_a_timeout_and_a_source_read(self):
        self.model = Scripted(ProviderError("chat_timeout"),HIT)
        self.say(FLIGHT)
        out = self.say("事后报告")
        self.assertEqual(out["decision"]["reason"],"chat_timeout")
        self.assertTrue(out["choices"] and self.ctx["retry_query"])
        self.assertNotIn("clarification",self.ctx)
        original = self.calls[-1].question
        self.assertIn("事后报告",original)
        read = self.say("E1 原文")
        self.assertEqual(read["citations"][0]["unit_id"],out["citations"][0]["unit_id"])
        retried = self.say("重试本题",action="followup")
        self.assertEqual(retried["status"],"source_only")
        self.assertEqual(self.calls[-1].question,original)
        self.assertNotIn("retry_query",self.ctx)

    def test_switching_topic_discards_retry_state(self):
        self.model = Scripted(ProviderError("chat_timeout"),HIT)
        self.say("登记由谁办理？")
        self.assertTrue(self.ctx.get("retry_query"))
        out = self.say("航班延误怎么办？")
        self.assertEqual(out["action"],"new")
        self.assertNotIn("retry_query",self.ctx)
        self.assertFalse(self.ctx.get("refs"))

    def test_timeout_without_a_candidate_retains_the_query_but_no_obsolete_reference(self):
        self.say("登记由谁办理？")
        self.assertTrue(self.ctx["refs"])
        def timeout(q):
            return dict(status="unavailable",answer="模型响应超时",citations=[],
                        decision=dict(action="error",reason="chat_timeout",partial=False))
        self.ctx,_ = dialogue.transition(self.sources,self.ctx,
            Turn(revision=self.n,message="注销如何办理？",action="new"),timeout,agent=self.run_agent)
        self.n += 1
        self.assertTrue(self.ctx["retry_query"])
        self.assertFalse(self.ctx.get("refs"))
        self.assertEqual(self.say("重试本题")["status"],"source_only")
        self.assertEqual(self.calls[-1].question,"注销如何办理？")

    def test_limit_distinct_followups_but_keep_verified_partial(self):
        self.model = Scripted(CHOICE, CHOICE|dict(slot="operation",options=["登记","注销"],
                                  status="partial",unanswered="怎么处理",citations=["E1.1"]))
        self.say("航班延误怎么处理？")
        self.assertEqual(self.say("第二个")["clarification"]["slot"],"subject")
        out = self.say("甲方")
        self.assertTrue(out["decision"]["partial"])
        self.assertEqual(out["status"],"partial")
        self.assertIn("甲方办理登记",out["answer"])
        self.assertNotIn("clarification",self.ctx)
        self.assertNotIn("哪项业务",out["answer"])

    def with_editions(self):
        base = self.sources.base
        base.rows["a"]["title"] = "中华人民共和国示例法(2021年版)"
        base.rows["b"]["title"] = base.rows["c"]["title"] = "中华人民共和国示例法(2026年7月1日起施行)"
        base.titles = {r["title"] for r in base.rows.values()}
        base.addresses = {(r["title"],article(r["label"])):[uid] for uid,r in base.rows.items()}

    def test_same_law_different_editions_and_year_in_one_or_two_replies(self):
        self.with_editions()
        for question,year,uid in [("示例法第一条原文","2021年版","a"),
                                  ("《中华人民共和国示例法》第一条","2026","c"),
                                  ("请查示例法第一条原文","选第二个","c")]:
            with self.subTest(question=question):
                out = self.say(question,action="new")
                self.assertEqual(out["decision"]["reason"],"ambiguous_version")
                self.assertEqual(len(out["clarification"]["options"]),2)
                reply = self.say(year)
                self.assertEqual(reply["citations"][0]["unit_id"],uid)
                self.assertEqual(self.calls[-1].question.count("示例法"),1)
        self.assertEqual(self.say("第一条原文",action="new")["decision"]["reason"],"ambiguous_document")
        self.assertEqual(self.say("示例法")["decision"]["reason"],"ambiguous_version")
        self.assertEqual(self.say("2021")["citations"][0]["unit_id"],"a")
        self.assertFalse(self.model.calls)

    def test_do_not_infer_applicability_from_edition_year_or_a_missing_label(self):
        self.with_editions()
        self.assertEqual(self.say("示例法第二条原文")["decision"]["reason"],"ambiguous_version")
        self.assertEqual(self.say("2021")["decision"]["reason"],"document_not_found")
        for text,reason in [("2020年版","version_not_found"),("现行的","unverified_version"),
                            ("最新的","unverified_version")]:
            self.say("示例法第一条原文",action="new")
            out = self.say(text)
            self.assertEqual(out["decision"]["reason"],reason)
            self.assertFalse(self.ctx.get("refs") or out["citations"])
        self.assertEqual(self.say("现行示例法第一条原文",action="new")["decision"]["reason"],"unverified_version")
        self.assertFalse(self.model.calls)

    def test_explicit_year_in_first_question_only_matches_a_real_title(self):
        self.with_editions()
        for message,uid in [("2026年版示例法第一条原文","c"),("示例法2021年版第一条原文","a"),
                            ("《示例法》2026年版第一条原文","c"),("《示例法(2021年版)》第一条原文","a")]:
            with self.subTest(message=message):
                self.assertEqual(self.say(message,action="new")["citations"][0]["unit_id"],uid)
        self.assertEqual(self.say("示例法2022年版第一条原文",action="new")["decision"]["reason"],"document_not_found")
        self.assertFalse(self.model.calls)

    def test_substantive_question_keeps_the_chosen_version_and_subject(self):
        self.with_editions()
        query = "根据《示例法》，登记由谁办理？"
        self.assertEqual(self.say(query)["decision"]["reason"],"ambiguous_version")
        self.assertFalse(self.model.calls)
        reply = self.say("2021年")
        self.assertEqual(self.calls[-1].question,query.replace("示例法","中华人民共和国示例法(2021年版)"))
        self.assertEqual(reply["citations"][0]["unit_id"],"a")

    def test_overflow_cannot_silently_discard_original_facts(self):
        self.say("飞机飞行中发生异常怎么办"+ "啊"*480)
        out = self.say("我需要补充这是一架正在进行飞行试验的飞机，想查询机长的相关规定。",action="followup")
        self.assertEqual(out["decision"]["reason"],"query_length")
        self.assertIn("clarification",self.ctx)
        self.assertEqual(len(self.calls),1)

    def test_followup_without_direct_evidence_keeps_the_checked_reference(self):
        self.say("登记由谁办理？")
        out = self.say("E1 有没有例外？")
        self.assertEqual(out["decision"]["action"],"insufficient_evidence")
        self.assertFalse(out["citations"])
        self.assertEqual(self.say("E1 原文")["status"],"source_only")

    def test_unknown_and_out_of_range_choices_are_never_used_as_indices(self):
        pending = clarification.broad_goal(FLIGHT)
        for text in ("好","是的","第二十九个","第九个","不知道","都不是","机组还是旅客"):
            got = clarification.resolve(pending,text)
            self.assertNotEqual(got and got[0],"refine",text)
        self.assertEqual(clarification.resolve(pending,"机长")[1],"机长")
        self.assertEqual(clarification.resolve(pending,"旅客")[1],"旅客应对")

    def test_old_reference_never_answers_a_new_gap(self):
        self.assertEqual(self.say("登记由谁办理？")["citations"][0]["ref"],"E1")
        self.model = Scripted(dict(status="empty",citations=[]))
        self.assertEqual(self.say("查询餐费补贴金额")["decision"]["reason"],"no_direct_evidence")
        missing = self.say("E1 原文")
        self.assertEqual(missing["decision"]["action"],"insufficient_evidence")
        self.assertNotIn("请补充",missing["answer"])
        self.assertFalse(missing["citations"])
        self.assertEqual(len(self.calls),2)

    def test_unconfirmed_phrase_is_not_a_confirmed_event(self):
        question = clarification.prompt("event","你指哪一种情况？",["设备失效","设备停止工作"])
        for message in ("我不确定是不是设备失效", "暂时只知道设备异常", "还未核实"):
            self.assertEqual(clarification.resolve(question,message)[0],"unknown")
        pending = clarification.broad_goal("航班延误怎么办")
        self.assertEqual(clarification.resolve(pending,"我想了解退票"),("refine","退票"))


def app(path):
    s,index = fixture()
    explorer = SimpleNamespace(catalog=SimpleNamespace(release="catalog",members=set(),outgoing={}))
    return make_app(s.base,index,{},live=True,session_path=path,explorer=explorer,reader=lambda *a:[])


class DecisionHTTP(unittest.TestCase):
    def test_restart_session_isolation_history_and_revision(self):
        model = Scripted(HIT)
        with TemporaryDirectory() as root, patch("qa_dev.api.Models",return_value=model):
            file = Path(root)/"sessions.db"
            with TestClient(app(file)) as http:
                a,b = start(http), start(http)
                x = send(http,a,0,FLIGHT).json()
                first = x["session"]["history"][0]
                self.assertEqual(first["clarification"],x["reply"]["clarification"])
                self.assertEqual(first["decision"]["reason"],"ambiguous_goal")
                self.assertNotIn("sources",first)
                self.assertEqual(first["agent"]["tools"],[])
                self.assertEqual(http.get("/sessions/current",headers=b).json()["context"],{})
                self.assertEqual(send(http,a,0,"第一个").status_code,409)
                self.assertEqual(send(http,a,1,"第一个",clarification={"slot":"subject"}).status_code,422)
            with TestClient(app(file)) as http:
                y = send(http,a,1,"旅客应对",action="followup").json()
                self.assertEqual(y["reply"]["status"],"source_only")
                self.assertEqual(y["session"]["history"][1]["decision"]["action"],"answer")
                self.assertIn("旅客应对",model.calls[0][1])
                self.assertEqual(http.get("/sessions/turns/2/sources/E1",headers=a).json()["focus"],"甲方办理登记。")
                self.assertEqual(http.post("/sessions/reset",json={"revision":2},headers=a).json()["context"],{})

    def test_same_classification_for_ask_and_turns(self):
        model = Scripted(dict(status="empty",citations=[]),dict(status="empty",citations=[]))
        with patch("qa_dev.api.Models",return_value=model), TestClient(app(":memory:")) as http:
            for q in [FLIGHT,"谁办理登记？"]:
                direct = http.post("/ask",json={"question":q}).json()
                body = send(http,start(http),0,q).json()
                self.assertEqual(body["reply"]["decision"],direct["decision"])
                self.assertEqual(body["session"]["history"][0]["decision"],direct["decision"])
                self.assertNotIn("sources",body["reply"])


if __name__=="__main__":
    unittest.main()
