import unittest

from check_dialogue_reports import dev_sources
from check_dialogue_routing import ROOT
from qa_dev import dialogue, references
from qa_dev.facts import Turn


class Conversation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = dev_sources()

    def setUp(self):
        self.requests, self.ctx, self.revision = [], {}, 0

    def query(self, request):
        self.requests.append(request)
        if request.question == "不相关的问题":
            return references.result("outside","其他")
        if request.question == "无缓存的问题":
            return references.result("unavailable","未缓存")
        if request.question == "追溯示例" and "confirmed" not in request.facts:
            return references.result("clarify","待确认",missing=["confirmed"])
        single = self.sources.by_name("archive")
        return references.result("source_only","模拟查到归档条文") | {
            "citations":[references.excerpt(single,"E1")]}

    def say(self, message, **options):
        turn = Turn(message=message, revision=self.revision, **options)
        self.ctx, out = dialogue.transition(self.sources, self.ctx, turn, self.query)
        self.revision += 1
        return out

    def complete(self):
        self.assertEqual(self.say(ROOT)["status"], "clarify")
        self.assertEqual(self.say("已确认损伤，符合报告标准。")["missing"],["emergency"])
        self.assertEqual(self.say("是")["missing"],["is_atc"])
        self.assertIn("12小时", self.say("否")["answer"])
        self.assertFalse(self.requests)

    def test_resume_interleaved_with_source(self):
        self.say(ROOT)
        self.assertIn("choices",self.say("依据是什么？"))
        self.assertEqual(self.say("E1")["citations"][0]["label"],"第七十五条")
        self.assertEqual(self.say("已确认，属于紧急事件，不涉及空管")["missing"],["reportable"])
        verified = self.say("是")
        self.assertIn("12小时",verified["answer"])
        self.assertEqual(self.ctx["basis"]["domestic"]["turn"], 1)
        self.assertEqual(self.ctx["basis"]["reportable"]["turn"], 5)
        self.assertEqual(self.say("E3 原文")["citations"][0]["label"],"第十四条")
        self.assertEqual(self.ctx["focus"], "E3")

    def test_hypothesis_vs_correction(self):
        self.complete()
        out = self.say("如果在境外呢？")
        self.assertIn("24小时",out["answer"])
        self.assertTrue(self.ctx["facts"]["domestic"])
        self.assertFalse(out["comparison"]["domestic"])
        self.assertIn("12小时",self.say("那报告时限呢？")["answer"])
        self.assertIn("24小时",self.say("更正，实际发生在境外")["answer"])
        self.assertFalse(self.ctx["facts"]["domestic"])
        self.assertEqual(self.say("补充条件",facts={"emergency":None})["missing"],["emergency"])
        self.assertEqual(self.say("E3")["status"],"clarify")

    def test_new_topic_does_not_inherit_facts_or_references(self):
        self.complete()
        self.say("技能考核的归档时限呢？")
        self.assertEqual(self.requests[-1].facts, {})
        self.assertEqual(self.ctx["topic"], "query")
        self.assertEqual(self.say("E3")["status"],"clarify")
        self.assertIn("工作日",self.say("那多久归档？")["citations"][0]["focus"])
        self.assertEqual(len(self.requests), 1)
        self.say("不相关的问题")
        self.assertEqual(self.ctx, {})
        self.assertEqual(self.say("请给出原文")["status"],"clarify")

    def test_multi_choice_then_point_and_reask(self):
        self.complete()
        out = self.say("那由谁负责？")
        self.assertEqual(len(out["choices"]),5)
        out = self.say("E2")
        self.assertEqual(out["citations"][0]["origin"],"context")
        self.assertNotIn("waiting_question",self.ctx)
        self.assertEqual(self.say("请看原文")["citations"][0]["ref"],"E2")

    def test_choice_by_ordinal(self):
        self.complete()
        self.assertEqual(self.say("看第二个依据")["citations"][0]["label"],"第二十八条")
        self.assertEqual(self.say("第三份文件的原文")["citations"][0]["label"],"第十四条")
        self.assertEqual(self.say("第一个依据里谁要确认？")["citations"][0]["label"],"第七十六条")

    def test_original_question_not_the_entire_chat(self):
        self.say("追溯示例")
        self.say("是")
        self.assertEqual(self.requests[-1].question, "追溯示例")
        self.assertEqual(self.requests[-1].facts, {"confirmed":True})
        self.say("无缓存的问题")
        self.assertFalse(self.ctx)

    def test_conflict_and_naked_yes(self):
        self.say(ROOT)
        self.assertEqual(self.say("是")["status"], "clarify")
        self.assertEqual(self.say("已确认，事发境外",facts={"domestic":True})["conflicts"],["domestic"])
        self.assertEqual(self.ctx["facts"], {"domestic":True})

    def test_no_citation_after_drift(self):
        self.complete()
        self.ctx["refs"][0]["sha"]="changed"
        self.assertEqual(self.say("E1")["status"],"invalid_evidence")
        self.assertFalse(self.ctx.get("refs"))

    def test_full_followup_and_distinct_event(self):
        self.say(ROOT)
        result = self.say("已确认是外来物损伤事件，符合报告标准，属于紧急事件，不涉及空管。")
        self.assertIn("12小时", result["answer"])
        self.assertEqual(self.ctx["basis"]["domestic"]["turn"],1)
        self.assertIn("12小时",self.say("这个外来物损伤事件还需要多久报告？")["answer"])
        self.say("这是另一起境外外来物损伤事件，需何时报告？")
        self.assertEqual(self.ctx["facts"],{"domestic":False})
        self.assertTrue(self.ctx["pending"])

    def test_asking_about_a_condition_does_not_set_it(self):
        self.say(ROOT)
        for message in ["我想知道怎么认定紧急事件？","是否属于紧急事件？"]:
            self.assertEqual(self.say(message)["status"],"clarify")
            self.assertEqual(self.ctx["facts"],{"domestic":True})

    def test_hypothetical_branch_does_not_replace_references(self):
        self.complete()
        old = self.ctx.copy()
        self.assertIn("24小时",self.say("如果事发地改为境外是否还要在12小时内提交？")["answer"])
        self.assertEqual(self.say("假如不是紧急事件呢？")["citations"][-1]["label"],"第十五条")
        self.assertEqual(self.ctx,old)
        self.assertEqual(self.say("E3")["citations"][0]["label"],"第十四条")
