import unittest

from qa_dev.facts import Turn
from qa_dev.routing import decide


ROOT = "境内运输机场发现航空器疑似受到外来物损伤。能确定12小时内提交报告表吗？"
CONTEXT = {"topic":"report","root":ROOT,"pending":["emergency"],
           "refs":[{"ref":"E1","label":"第七十五条"}]}


def plan(text, ctx=CONTEXT, **kwargs):
    return decide(ctx, Turn(revision=1, message=text, **kwargs))


class Routes(unittest.TestCase):
    def test_start_resume_and_compare(self):
        self.assertEqual(plan(ROOT,{}).kind,"report_new")
        self.assertEqual(plan("已确认，符合报告标准").kind,"report_continue")
        self.assertEqual(plan("是").delta.values, {"emergency":True})
        self.assertTrue(plan("如果改为境外呢？").hypothetical)
        self.assertFalse(plan("更正，事发地点为境外").hypothetical)
        self.assertEqual(plan("那报告时限呢？").kind,"report_continue")

    def test_new_subject_clears_carryover(self):
        for message in ["那托运行李延误的话怎么办？", "第八条说了什么？",
                        "谁组织残损航空器演练？","境内发生的事件调查由谁负责？",
                        "《运输机场外来物防范管理办法》第二十七条"]:
            self.assertEqual(plan(message).kind,"new",message)
        self.assertEqual(plan("换个话题，已确认").message,"已确认")
        self.assertEqual(plan("是",action="new").delta.values,{})
        self.assertEqual(plan("地点改成境外",action="new").kind,"new")

    def test_sources_followups_and_ambiguity(self):
        self.assertEqual(plan("E1 原文").kind,"source")
        self.assertEqual(plan("第七十五条的原文呢？").kind,"source")
        self.assertEqual(plan("E1 中谁负责？").kind,"followup")
        self.assertEqual(plan("由谁负责？").kind,"followup")
        self.assertEqual(plan("多久一次？",{}).kind,"unclear")
        self.assertEqual(plan("谁上传签字确认表？",{}).kind,"new")
        self.assertEqual(plan("它呢").kind,"unclear")
        self.assertEqual(plan("能否合并实施？",dict(root="演练",topic="query")).kind,"followup")
        self.assertEqual(plan("这个病例",action="source").kind,"source")
        self.assertEqual(plan("是",dict(root="示例",topic="query",pending=["is_atc"])).kind,"resume")
