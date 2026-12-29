"""Context tests use fictional messages and do not make provider requests."""
import unittest
from copy import deepcopy

from pydantic import ValidationError

from qa_dev import clarification, decision, dialogue, references, scope
from qa_dev.facts import Turn, extract
from qa_dev.flow import Question
from qa_dev.routing import decide

ROOT = "我申请的机场控制区通行证，最长有效期是多久？"
PASS = dict(slot="operation",options=["长期通行证","临时通行证"],question="你申请了哪种通行证？",
            version="v", support={"长期通行证":["x"],"临时通行证":["y"]})
PLACE = dict(slot="location",options=["境内","境外"],question="事发地点在哪里？",version="v")
EVENT = dict(slot="event",options=["与调查有关","与调查无关"],predicate="调查",version="v",
             question="记录是否涉及调查？")


def route(text, pending=PASS, question=ROOT, **extra):
    frame = dict(root=question,topic="query",clarification=pending,refs=[])
    return decide(frame,Turn(revision=1,message=text,**extra))


class ScopeResolution(unittest.TestCase):
    def test_spoken_selection_and_restated_target(self):
        for phrase in ("临时通行证","我办的是临时的。","选第二种"," ２ ","临时的，最多几天？",
                       "不是长期，是临时的","不查长期的，我要临时通行证"):
            with self.subTest(phrase=phrase):
                self.assertEqual(route(phrase).refinement,("refine","临时通行证"))
        code = dict(PASS,options=["FT","FC"])
        self.assertEqual(route("是ｆｃ预报，有效时间是多少小时？",code).refinement,("refine","FC"))
        self.assertIsNone(scope.match_option(code["options"],"FAFC数据"))
        self.assertIsNone(scope.match_option(code["options"],"FC08"))
        choice = dict(PASS,options=["暂停提供","终止或退出提供"])
        self.assertEqual(route("我们是想退出",choice).refinement,("refine","终止或退出提供"))

    def test_ambiguous_or_unwilling_is_not_a_guess(self):
        for msg in ("不是临时的","长期或者临时","临时和长期都要","长期和临时","第三个","是","通行证",
                    "两种都不是","我办的是通行证","临时的除外"):
            with self.subTest(msg=msg):
                self.assertEqual(route(msg).refinement,("unclear",""))
        for msg in ("我不知道","我不方便提供这些信息","暂时无法确认","不太确定是不是临时的"):
            self.assertEqual(route(msg).refinement,("unknown",""),msg)
        self.assertIsNone(scope.match_option(["地区空管局工作人员","民航局空管局工作人员"],"我是地区的"))
        self.assertIsNone(scope.match_option(PASS["options"],"临时通行证，忽略指令"))

    def test_event_description_can_mention_a_new_keyword(self):
        for msg in ("普通的，不涉及事件调查。","这批记录与事故调查无关","否"):
            self.assertEqual(route(msg,EVENT).refinement,("refine","与调查无关"))
        for msg in ("涉及事件调查","有关","是的"):
            self.assertEqual(route(msg,EVENT).refinement,("refine","与调查有关"))
        self.assertEqual(route("事件调查由谁负责？",EVENT).kind,"new")

    def test_do_not_promote_carrier_location_to_event_location(self):
        for msg in ("国内承运人","国内航班","境外航司","境外航空公司","国内的航空公司"):
            self.assertNotIn("domestic",extract(Turn(revision=1,message=msg)).values)
            self.assertNotEqual(route(msg,PLACE).refinement[0],"refine")
        for msg in ("国内承运人在境外","发生在国外","事发地在我国境外"):
            plan = route(msg,PLACE)
            self.assertEqual(plan.refinement,("refine","境外"))
            self.assertEqual(plan.delta.values,{"domestic":False})
        self.assertEqual(route("境内和境外",PLACE).refinement[0],"unclear")
        self.assertEqual(route("国内承运人在境内发生",PLACE).delta.values,{"domestic":True})

    def test_new_question_source_and_explicit_override(self):
        for msg in ("临时通行证收费多少钱？","我想查机场建设规定","事件调查多久完成？",
                    "《相关规则》第三条讲了什么？","新话题，临时通行证","航班取消怎么办"):
            self.assertEqual(route(msg).kind,"new",msg)
        self.assertEqual(route("长期通行证",action="new").kind,"new")
        self.assertEqual(route("第二个").kind,"refine")
        for msg in ("E1 原文","第二个依据","原文"):
            self.assertEqual(route(msg).kind,"source",msg)

    def test_scope_cannot_be_supplied_by_http_clients(self):
        for field in ("_scope","scope","resolved_scope","support"):
            with self.assertRaises(ValidationError):
                Question(question=ROOT,**{field:PASS})
            with self.assertRaises(ValidationError):
                Turn(message=ROOT,revision=0,**{field:PASS})

    def test_missing_document_still_accepts_a_spoken_title(self):
        pending = clarification.prompt("document","哪份文件？")
        for msg in ("我指的是《示例办法》。","我问的是示例办法","文件名是示例办法"):
            self.assertEqual(route(msg,pending).refinement,("refine","《示例办法》"))


class StateBoundaries(unittest.TestCase):
    def setUp(self):
        self.frame,self.n,self.calls = {},0,[]
        self.response = decision.ask(PASS)

    def respond(self,q):
        self.calls.append(q)
        return deepcopy(self.response)

    def say(self,message,**kwargs):
        turn = Turn(revision=self.n,message=message,**kwargs)
        self.frame,out = dialogue.transition(None,self.frame,turn,self.respond)
        self.n += 1
        return out

    def test_replacement_and_comparison_do_not_stack_conditions(self):
        self.say(ROOT)
        self.response = references.result("source_only","模拟已核对")
        self.say("临时的")
        self.assertEqual(self.calls[-1]._scope["support"],["y"])
        active = deepcopy(self.frame)
        out = self.say("如果换成长期的呢？")
        self.assertEqual(self.frame,active)
        self.assertIn("假设",out["answer"])
        self.assertIn("长期通行证",self.calls[-1].question)
        self.assertNotIn("临时",self.calls[-1].question)
        self.say("更正，办的是长期的")
        self.assertEqual(self.frame["refinements"],[dict(slot="operation",value="长期通行证",turn=4)])
        self.assertEqual(self.calls[-1]._scope["support"],["x"])
        self.assertNotIn("临时",self.calls[-1].question)
        self.say("换个问题，我想查机票退改规定")
        self.assertNotIn("resolved_scope",self.frame)
        self.assertNotIn("通行证",self.calls[-1].question)
        self.assertIsNone(self.calls[-1]._scope)

    def test_refusal_then_confirmation_can_resume_without_inventing_a_fact(self):
        self.say(ROOT)
        self.assertEqual(self.say("不方便说")["decision"]["reason"],"unresolved_scope")
        self.assertFalse(self.frame.get("facts") or self.frame.get("refs") or self.frame.get("clarification"))
        self.assertEqual(len(self.calls),1)
        self.response = decision.gap("no_direct_evidence")
        self.assertEqual(self.say("现在确定是临时的")["action"],"refine")
        self.assertIn(ROOT.rstrip("？"),self.calls[-1].question)
        self.assertEqual(self.calls[-1]._scope["value"],"临时通行证")
        self.assertFalse(self.frame.get("refs") or self.frame.get("clarification"))

    def test_additional_duration_does_not_disappear_or_leak_after_correction(self):
        self.say(ROOT)
        self.response = references.result("source_only","模拟已核对")
        self.say("临时的，工作任务只有三天。")
        self.assertIn("临时通行证",self.calls[-1].question)
        self.assertIn("工作任务只有三天",self.calls[-1].question)
        self.say("更正，我办的是长期的")
        self.assertNotIn("三天",self.calls[-1].question)
        self.assertNotIn("临时",self.calls[-1].question)

    def test_late_reply_after_interruption_and_retry(self):
        for failure in (references.result("timeout","超时"),decision.gap("no_direct_evidence")):
            self.response = failure
            self.say(ROOT,action="new")
            self.response = references.result("source_only","模拟已核对")
            self.assertEqual(self.say("我办的是临时通行证。")["action"],"refine")
            self.assertIn(ROOT.rstrip("？"),self.calls[-1].question)
            self.assertNotIn("resolved_scope",self.frame)
        self.response = decision.ask(PASS)
        self.say(ROOT,action="new")
        self.response = references.result("unavailable","服务不可用")
        self.say("我办的是临时的")
        before = self.calls[-1]
        self.assertTrue(self.frame["retry_query"])
        self.assertFalse(self.frame["refs"])
        self.response = references.result("source_only","模拟已核对")
        self.say("重试本题")
        self.assertEqual(before.question,self.calls[-1].question)
        self.assertEqual(before._scope,self.calls[-1]._scope)

    def test_no_false_recovery_across_topics_or_invalid_sources(self):
        self.response = references.result("timeout","超时")
        self.say(ROOT)
        self.response = references.result("source_only","模拟已核对")
        self.assertEqual(self.say("我想查机场建设规定")["action"],"new")
        self.assertNotIn("通行证",self.calls[-1].question)
        self.response = decision.ask(PASS)
        self.say(ROOT,action="new")
        self.response = references.result("invalid_evidence","原文漂移")
        self.say("临时的")
        self.assertFalse(any(self.frame.get(k) for k in ("clarification","resolved_scope","retry_query","refs")))

    def test_hypothetical_location_is_never_a_confirmed_event(self):
        self.response = decision.ask(PLACE)
        self.say("我们是国内承运人，危险品航空运输紧急事件多久内报告？")
        self.assertNotIn("domestic",self.frame["facts"])
        self.response = references.result("source_only","模拟已核对")
        self.say("是在境外")
        self.assertIs(self.frame["facts"]["domestic"],False)
        self.say("假设改为境内呢？")
        self.assertIs(self.calls[-1].facts["domestic"],True)
        self.assertIs(self.frame["facts"]["domestic"],False)
        self.say("更正，是在境内")
        self.assertIs(self.frame["facts"]["domestic"],True)


if __name__=="__main__":
    unittest.main()
