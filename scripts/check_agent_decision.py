"""Small deterministic examples. No network, model keys or database writes."""
from types import SimpleNamespace
import unittest

from check_dialogue_references import sample
from qa_dev import clarification, decision, local_lookup
from qa_dev.cross_index import article
from qa_dev.development import DevelopmentCorpus
from qa_dev.flow import Question, run_scoped
from qa_dev.provider import ProviderError


class Scripted:
    live = True

    def __init__(self, *answers, intent="lookup"):
        self.answers = iter(answers)
        self.intent = intent
        self.calls = []

    def embed(self, texts):
        self.calls.append(("embed",texts[0]))
        return [[.5]]

    def chat(self, stage, prompt, data):
        self.calls.append((stage,data["question"]))
        if stage=="parse":
            return dict(intent=self.intent,terms=[])
        choice = next(self.answers)
        if isinstance(choice, Exception):
            raise choice
        return choice

    def close(self):
        pass


def fixture():
    rows = {
        "a": sample("a","第一条","甲方办理登记。乙方办理注销。"),
        "b": sample("b","第二条","甲方保存登记材料。"),
        "c": sample("c","第一条","甲方移交档案。"),
    }
    rows["c"]["title"] = "归档规则"
    for row in rows.values():
        row["body_text"] = row["span"][2]
    base = DevelopmentCorpus.__new__(DevelopmentCorpus)
    base.release,base.pilot,base.rows,base.pieces = "fixture",True,rows,{}
    base.clause = rows.__getitem__
    base.addresses = {(r["title"],article(r["label"])):[u] for u,r in rows.items()}
    base.titles = {r["title"] for r in rows.values()}
    source = SimpleNamespace(base=base,clause=base.clause,release=base.release,explorer=None)
    index = SimpleNamespace(search=lambda vector:[
        dict(unit_id=uid,score=1-i/10) for i,uid in enumerate(rows)])
    return source,index


FLIGHT = "飞机在飞行中发生发动机异常怎么办"
CHOICE = dict(status="clarify",citations=[],slot="subject",options=["甲方","乙方"])
HIT = dict(status="found",citations=["E1.1"])
SPLIT = "谁办理登记？收费标准是多少？"


class EvidenceDecisions(unittest.TestCase):
    def setUp(self):
        self.sources,self.index = fixture()

    def run_query(self, *choices, question="谁办理登记？", intent="lookup"):
        self.model = Scripted(*choices,intent=intent)
        return run_scoped(self.sources,Question(question=question),models=self.model,index=self.index,
                          reader=lambda *args:[])

    def test_verified_answer_and_no_generated_advice(self):
        out = self.run_query(HIT | dict(answer="伪造结论"))
        self.assertEqual(out["decision"], dict(action="answer",reason="verified_source",partial=False))
        self.assertEqual(list(out["sources"]),["E1"])
        self.assertEqual(out["citations"][0]["focus"],"甲方办理登记。")
        self.assertNotIn("伪造",out["answer"])

    def test_absence_is_not_a_question_or_a_negative_conclusion(self):
        for vote in [dict(status="empty",citations=[]),dict(status="clarify",citations=[]),
                     CHOICE | dict(options=["甲方","丙方"]),CHOICE | dict(slot="unsupported"),
                     CHOICE | dict(options=["甲方","甲方"]),CHOICE | dict(options="甲方"),
                     CHOICE | dict(options=["甲方",{}]),CHOICE | dict(slot=None)]:
            with self.subTest(vote=vote):
                out = self.run_query(vote)
                self.assertEqual((out["status"],out["decision"]["reason"]),("empty","no_direct_evidence"))
                self.assertFalse(out.get("clarification") or out["hits"] or out["citations"] or out.get("sources"))
                self.assertNotIn("请补充",out["answer"])

    def test_conditions_must_be_visible_and_not_already_specified(self):
        out = self.run_query(CHOICE,question="办理手续有哪些规定？")
        self.assertEqual(out["decision"]["reason"],"missing_scope")
        self.assertEqual(out["clarification"]["options"],["甲方","乙方"])
        self.assertEqual(self.run_query(CHOICE,question="甲方办理登记有哪些规定？")["status"],"empty")

    def test_conflict_and_rejected_proposal_never_ask_for_a_title(self):
        out = self.run_query(CHOICE | dict(reason="conflicting_sources"))
        self.assertEqual(out["decision"]["reason"],"conflicting_sources")
        self.assertFalse(out["citations"])
        self.assertNotIn("clarification",out)

    def test_keyword_candidates_are_not_a_demand_for_user_facts(self):
        out = local_lookup.lookup(self.sources.base,"谁交接档案",selected=self.sources.base.rows)
        self.assertEqual(out["decision"]["reason"],"keyword_only")
        self.assertEqual(out["decision"]["action"],"insufficient_evidence")
        self.assertEqual(len(out["choices"]),3)
        self.assertNotIn("clarification",out)

    def test_timeout_before_planning_keeps_checked_clauses_without_claiming_an_answer(self):
        class Timeout(Scripted):
            def chat(self, stage, prompt, data):
                self.calls.append((stage,data["question"]))
                raise ProviderError("chat_timeout")
        model = Timeout()
        out = run_scoped(self.sources,Question(question="谁办理登记？"),models=model,index=self.index,
                         reader=lambda *args:[])
        self.assertEqual(out["status"],"unavailable")
        self.assertEqual(out["decision"],dict(action="error",reason="chat_timeout",partial=False))
        self.assertNotIn("clarification",out)
        self.assertTrue(out["choices"] and out["citations"])
        self.assertEqual([stage for stage,_ in model.calls],["parse","embed"])
        self.index.search = lambda vector: []
        out = run_scoped(self.sources,Question(question="收费多少？"),models=model,index=self.index,
                         reader=lambda *args:[])
        self.assertEqual(out["decision"]["reason"],"chat_timeout")
        self.assertEqual(out["citations"],[])

    def test_exact_original_is_local_but_a_question_on_the_article_requires_selection(self):
        out = self.run_query(question="《归档规则》第一条的原文是什么？")
        self.assertEqual(out["status"],"source_only")
        self.assertEqual(out["citations"][0]["unit_id"],"c")
        self.assertEqual(self.model.calls,[])
        out = self.run_query(dict(status="empty",citations=[]),question="《归档规则》第一条原文如何规定收费标准？")
        self.assertEqual(out["decision"]["reason"],"no_direct_evidence")
        self.assertGreater(len(self.model.calls),0)

    def test_conflict_hint_has_priority_over_suggested_quote(self):
        out = self.run_query(HIT | dict(reason="conflicting_sources"))
        self.assertEqual(out["decision"]["reason"],"conflicting_sources")
        self.assertFalse(out["citations"] or out.get("sources"))

    def test_independent_questions_can_use_one_checked_sentence(self):
        out = self.run_query(HIT | dict(status="partial",unanswered="收费标准是多少"),question=SPLIT,intent="multi")
        self.assertEqual(out["status"],"partial")
        self.assertEqual(out["decision"]["action"],"insufficient_evidence")
        self.assertTrue(out["decision"]["partial"])
        self.assertIn("甲方办理登记。",out["answer"])
        self.assertIn("收费标准是多少",out["answer"])
        self.assertEqual(out["agent"]["graph_hops"],0)
        self.assertEqual(out["agent"]["stop"],out["status"])

    def test_partial_with_a_grounded_clarification(self):
        vote = CHOICE | dict(status="partial",unanswered="收费标准",citations=["E1.1"])
        out = self.run_query(vote,question=SPLIT)
        self.assertEqual(out["status"],"clarify")
        self.assertTrue(out["decision"]["partial"])
        self.assertEqual(out["citations"][0]["ref"],"E1")
        self.assertIn(out["clarification"]["question"],out["answer"])

    def test_partial_requires_both_a_real_span_and_an_actual_subquestion(self):
        for missing in ("给出虚构答案",None,SPLIT):
            out = self.run_query(HIT | dict(status="partial",unanswered=missing),question=SPLIT)
            self.assertEqual((out["status"],out["citations"]),("empty",[]))
        for invalid in [[],["E9.1"],["E1.1","E1.1"],["E2.999"]]:
            vote = dict(status="partial",unanswered="收费标准",citations=invalid)
            out = self.run_query(vote,question=SPLIT)
            self.assertEqual((out["status"],out["decision"]["action"]),("invalid_evidence","error"))
            self.assertFalse(out["citations"])

    def test_distinct_failures(self):
        out = self.run_query(ProviderError("timeout"))
        self.assertEqual(out["status"],"unavailable")
        self.assertEqual(out["decision"]["action"],"error")
        self.index.search = lambda v:[]
        out = self.run_query()
        self.assertEqual(out["decision"]["reason"],"no_candidates")
        self.assertEqual([call[0] for call in self.model.calls],["parse","embed"])

    def test_document_collision_unknown_document_and_unambiguous_number(self):
        out = self.run_query(question="请查第一条的原文")
        self.assertEqual(out["decision"]["reason"],"ambiguous_document")
        self.assertEqual(set(out["clarification"]["options"]),{"《演示文件》","《归档规则》"})
        self.assertFalse(self.model.calls)
        out = self.run_query(question="《不在库的规则》第一条")
        self.assertEqual(out["decision"]["reason"],"document_not_found")
        self.assertFalse(self.model.calls or out["citations"])
        out = self.run_query(HIT,question="《归档规则》第一条")
        self.assertEqual(out["citations"][0]["unit_id"],"c")

    def test_open_goal_is_not_an_unsupported_claim(self):
        for msg in [FLIGHT,"空中出现客舱失压怎么处理？","航班延误了怎么办","行李丢失怎么办"]:
            with self.subTest(msg=msg):
                out = self.run_query(question=msg)
                self.assertEqual(out["decision"]["reason"],"ambiguous_goal")
                self.assertFalse(self.model.calls or out["agent"]["tools"] or out["citations"])
                self.assertNotIn("条号",out["answer"])
        for precise in ["汽车发动机故障怎么办","航班延误时旅客如何改签","发动机异常时机组如何处理",
                        "行李延误时承运人有什么要求","空中颠簸后由谁报告？"]:
            self.assertIsNone(clarification.broad_goal(precise))

    def test_unquoted_catalog_title_does_not_need_a_second_confirmation(self):
        for question in ("查归档规则第一条原文","请帮我查归档规则中的第一条","归档规则第一条的原文是什么",
                         "请查《归档规则》第一条原文"," 归档规则 第 1 条 全文"):
            with self.subTest(question=question):
                answer = self.run_query(question=question)
                self.assertEqual(answer["decision"]["reason"],"verified_source")
                self.assertEqual(answer["citations"][0]["unit_id"],"c")
                self.assertFalse(self.model.calls)
        for question in ("不是归档规则第一条","归档规则和演示文件第一条","新归档规则第一条",
                         "演示文件第一条与归档规则第一条","归档规则关于材料的第一条"):
            self.assertNotEqual(self.run_query(question=question)["decision"]["action"],"answer")
        out = self.run_query(dict(status="empty"),question="归档规则第一条原文有收费金额吗？")
        self.assertEqual(out["decision"]["reason"],"no_direct_evidence")
        self.assertTrue(self.model.calls)

    def test_second_question_requires_paired_evidence_and_unresolved_facts(self):
        msg = FLIGHT + "，我关心机组处置"
        text = "在液压系统失效，或者停止液压系统工作时，机长核对记录。"
        self.assertIsNone(clarification.event_question(msg,{"E1":sample("x","第一条",text)}))
        msg = "飞机飞行中液压系统异常，机组怎么办？"
        rows = {"E1":sample("x","第一条",text)}
        pending = clarification.event_question(msg,rows)
        self.assertEqual(pending["options"],["液压系统失效","停止液压系统工作","尚未确认"])
        self.assertIsNone(clarification.event_question(msg+"已经失效",rows))
        self.assertIsNone(clarification.event_question(msg.replace("机组","旅客"),rows))
        self.assertIsNone(clarification.event_question(msg,{"E1":sample("x","第一条","机长核对记录。")}))
        self.assertEqual(clarification.resolve(pending,"第三个")[0],"unknown")
        self.assertEqual(clarification.resolve(pending,"尚未确认")[0],"unknown")


class ConditionalOverview(unittest.TestCase):
    def setUp(self):
        self.root = "航班延误怎么办"
        self.text = ("第一条 航班发生延误，服务方应当按照下列情形办理：\n"
                     "（一）甲方原因，安排餐食和住宿。\n"
                     "（二）乙方原因，协调餐食和住宿，但有例外。\n"
                     "（三）中途停留，提供餐食或者住宿。")
        self.ask = dict(status="clarify",slot="event",options=["甲方原因","乙方原因","中途停留"])

    def run_list(self, proposal, *, body=None, root=None, scope="餐食和住宿", duplicate=False):
        sources = {"E1":sample("m","第一条",body or self.text)}
        if duplicate:
            sources["E2"] = sample("other","第一条",self.text)
        question = clarification.refined_query(root or self.root,[dict(slot="purpose",value=scope)])
        return decision.assess(Scripted(proposal),question,sources,development=True)

    def test_general_request_returns_whole_verified_list_with_exceptions(self):
        for vote in [self.ask,dict(status="found",citations=["E1.2"])]:
            result = self.run_list(vote)
            self.assertTrue(result["decision"]["conditional"])
            self.assertEqual(result["decision"]["action"],"answer")
            self.assertEqual(result["citations"][0]["focus"],self.text)
            self.assertNotIn("clarification",result)
        other = self.text.replace("航班","行李").replace("延误","丢失").replace("餐食和住宿","赔偿要求").replace("餐食或者住宿","赔偿要求")
        self.assertTrue(self.run_list(self.ask,body=other,root="行李丢失了怎么办",scope="赔偿要求")["decision"]["conditional"])

    def test_do_not_assign_user_facts_or_cite_a_nonmatching_list(self):
        for changes in [dict(root="我在始发地航班延误怎么办"),dict(root="航班取消怎么办"),
                        dict(scope="退票或改签"),dict(duplicate=True),
                        dict(body=self.text.replace("（二）","（四）")),
                        dict(body=self.text.replace("餐食或者住宿","交通安排")),
                        dict(body=self.text+"另有说明。其他情形除外。详见附录。")]:
            with self.subTest(changes=changes):
                result = self.run_list(self.ask,**changes)
                self.assertEqual(result["decision"]["action"],"clarify")
                self.assertFalse(result["citations"])

    def test_no_keyword_override_of_conflicts_no_evidence_or_invented_options(self):
        for proposal in [dict(status="empty"),self.ask|dict(reason="conflicting_sources"),
                         self.ask|dict(options=["甲方原因","并不存在的原因"])]:
            result = self.run_list(proposal)
            self.assertEqual(result["decision"]["action"],"insufficient_evidence")
            self.assertFalse(result["citations"])


if __name__=="__main__":
    unittest.main()
