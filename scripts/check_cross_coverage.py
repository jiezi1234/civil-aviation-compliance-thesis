"""Regression and adversarial checks for reference extraction, scopes and answer coverage."""
from collections import Counter
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import caac_source_graph as sg
from check_agent_decision import HIT, Scripted, fixture
from check_agent_flow import Model
from check_cross_search import FILING, MATERIALS, SMOKE, EVENT, FACTS
from check_cross_support import development
from check_dialogue_reports import dev_sources
from qa_dev import cross_route, decision
from qa_dev.cross_index import direct, item_scopes, normalized
from qa_dev.cross_reply import query
from qa_dev.cross_scope import introduction
from qa_dev.cross_search import PathRequest, locate
from qa_dev.flow import Question, run_scoped

SERVICE = "《民用航空通信导航监视设备飞行校验组织与实施工作细则》"
AUTHORITY = "《民用航空适航委任代表和委任单位代表管理规定》"
BOARD = "《民用航空人员体检合格证管理规则》"
DANGER = "《民用航空危险品运输管理规定》"


def row(uid, label, body="", version="home", heading="[]"):
    text = label+" "+body
    return dict(unit_id=uid,doc_version_id=version,body_text=text,label=label,heading_path=heading,
                body_sha256=sg.digest(text),file_sha256="file-"+version,catalog_code="A-1")


def references(body,*others,foreign=None,extra=(),label="第一条"):
    left = row("a",label,body,heading='["第一章总则"]')
    rows = {r["unit_id"]:r for r in (left,*others)}
    db = SimpleNamespace(execute=lambda sql: [*rows.values(),*extra])
    return list(direct(rows,foreign or {},db,Counter()))


class LiteralCitations(unittest.TestCase):
    def test_local_predicate_and_whitespace(self):
        for cue in ["遇到第 二 条所述情形","有第二条所列行为","应当符合本规则 B 章 第 2 条规定",
                    "按照本规程第二条办理","执行本规定的第二条"]:
            with self.subTest(cue=cue):
                edge, = references(cue,row("b","第二条"))
                a,b,quote = edge.evidence[0]["span"]
                self.assertEqual(("第一条 "+cue)[a:b],quote)
                self.assertEqual(edge.dst,"b")

    def test_title_is_inherited_even_when_missing_or_ambiguous(self):
        sentence = "依据《异地管理规定》第二条、第三条所列内容。"
        rows = [row("b","第二条"),row("c","第三条"),row("y","第二条",version="other"),
                row("z","第三条",version="other")]
        for ids in [set(),{"other","omitted"}]:
            self.assertEqual(references(sentence,*rows,foreign={"异地管理规定":ids}),[])
        found = references(sentence,*rows,foreign={"异地管理规定":{"other"}})
        self.assertEqual([e.dst for e in found],["y","z"])
        self.assertIn("《异地管理规定》第二条、第三条",found[-1].evidence[0]["span"][2])
        wrong = sentence.replace("》","》（B-2）")
        self.assertFalse(references(wrong,*rows,foreign={"异地管理规定":{"other"}}))

    def test_reject_implicit_foreign_or_unresolved_local_address(self):
        for body in ["依照其他文件第二条所列情形","依照民用航空法第二条规定","见第二条之一",
                     "本规定第二条第（错误）项", "删除第二条所列文字","按照第一条办理",
                     "修改为“第二条规定如下”", "依照《未收录文件》中的第二条规定"]:
            self.assertFalse(references(body,row("b","第二条")),body)
        self.assertFalse(references("按照本规定第二条办理",row("b","第二条"),extra=[row("x","第2条")]))
        self.assertFalse(references("本章第二条规定",row("b","第二条",heading='["第二章登记"]')))
        self.assertFalse(references("本规定第一章第二条",row("b","第二条",heading='["第三章"]')))
        self.assertFalse(references("参照第二条规定",row("b","第二条",version="another")))

    def test_ranges_have_endpoints_only_and_keep_opaque_restrictions(self):
        targets = [row("b","第二条"),row("c","第三条"),row("d","第四条")]
        edges = references("按照本规定第二条至第四条办理。",*targets)
        self.assertEqual([e.dst for e in edges],["b","d"])
        for spec in ["第一款至第三款","第（一）至（三）项","第一、二、三款","（a）款和（c）款"]:
            edge, = references("按照本规定第二条"+spec+"办理",*targets)
            self.assertEqual((edge.qualifier,len(edge.evidence)),(spec,2))

    def test_shared_decimal_ending_and_internal_qualifier(self):
        text = "需符合第77.2、77.4和77.6条。按照第77.2(a)(3)条办理。"
        edges = references(text,row("b","第77.2条"),row("c","第77.4条"),row("d","第77.6条"),
                           label="第77.1条")
        self.assertEqual([e.dst for e in edges],["b","c","d","b"])
        self.assertEqual(edges[-1].qualifier,"(a)(3)")
        self.assertEqual(edges[-1].evidence[0]["span"][2],"第77.2(a)(3)条")
        for body in ["依据77.2条规定","见附录A77.2条","CCAR77.2条规定"]:
            self.assertFalse(references(body,row("b","第77.2条"),label="第78.1条"))

    def test_lettered_parent_and_nested_item_have_separate_bounds(self):
        body = ("第77.1条标题(a)第一组\n(1)一\n(i)小项\n(ii)小项\n(2)二。\n"
                "(3)本规定第77.2条。\n(b)第二组\n(3)本规定第77.3条。\n另起一段。")
        for spec,part in [("(a)(3)","77.2"),("（a）款第（３）项","77.2"),("(b)款(3)项","77.3")]:
            (a,b), = item_scopes(spec,body)
            self.assertEqual(body[a:b].strip(),f"(3)本规定第{part}条。")
        for spec in ("第三项","(a)(9)","(a)款至(b)款","第一款","(a)(2)(iii)"):
            self.assertFalse(item_scopes(spec,body))
        self.assertFalse(item_scopes("(b)",body+"\n(b)重复"))

    def test_introduction_must_be_the_actual_list_head(self):
        text = "第一条 资料包括：\n（一）其他事项；\n（二）表格。"
        self.assertEqual(introduction(text,item_scopes("第（二）项",text)),"第一条 资料包括：")
        for body in (text.replace("包括：","另行处理。"),text.replace("（一）","（十）")):
            self.assertFalse(introduction(body,item_scopes("第（二）项",body)))
        body = "第1.2条\n(a)甲应当提供：\n(1)资料；\n(2)表格。\n(b)乙应当提供：\n(1)证据；\n(2)意见。"
        self.assertEqual(introduction(body,item_scopes("(b)(2)",body)),"(b)乙应当提供：")

    def test_no_spill_into_an_unnumbered_paragraph(self):
        body = "第二条 说明\n（一）本规定第四条。\n后续另见本规定第五条。"
        (a,b), = item_scopes("第一项",body)
        self.assertIn("第四条",body[a:b])
        self.assertNotIn("第五条",body[a:b])


class Coverage(unittest.TestCase):
    def setUp(self):
        self.graph = development()

    def ask(self,text,**params):
        path = cross_route.parse(text)
        return query(self.graph,path,**params)

    def test_forward_chain_not_inferred_as_inverse(self):
        for q in ["有哪条两跳引用链","有哪些两跳引用路径","有哪一条引用链"]:
            plan = cross_route.parse("从"+FILING+"到"+MATERIALS+"，"+q+"？")
            self.assertEqual(plan.relations,["REFERS_TO"])
        for q in ("哪些条款引用了"+FILING,"哪条直接引用了"+FILING,FILING+"被谁引用",
                  "从"+FILING+"到"+MATERIALS+"和第四十八条有几跳",FILING+"反向追溯两跳"):
            with self.assertRaises(cross_route.InvalidRequest,msg=q):
                cross_route.parse(q)

    def test_decimal_three_levels_and_no_missing_middle(self):
        q = "从"+AUTHORITY+"第183.43条到第183.61(a)(3)条有哪条两跳引用链？"
        r = self.ask(q)
        self.assertEqual(r["status"],"source_only")
        self.assertIn("第183.43条 [E1] → 第183.53条 [E2] → 第183.61条(a)(3) [E3]",r["answer"])
        proof = r["paths"][0]["steps"][1]["evidence"][-1]
        self.assertEqual((proof["role"],proof["ref"]),("被引项","E3"))
        self.assertTrue(proof["span"][2].startswith("(3)"))
        self.assertFalse(r["coverage"]["unresolved_scope"])
        self.assertFalse(self.ask(q.replace("(a)(3)","(a)(2)"))["paths"])

    def test_repeated_quotes_are_not_extra_destinations(self):
        result = self.ask("《民用航空行政许可工作规则》第三十一条引用了哪些条款？")
        self.assertEqual((result["search"]["total"],result["search"]["distinct"]),(2,1))
        self.assertNotEqual(*[a["positions"] for a in result["alternatives"]])
        self.assertEqual(result["coverage"]["verified"],1)
        self.assertEqual(len(result["citations"]),2)

    def test_all_requested_targets_use_verified_common_references(self):
        q = SERVICE+"第八条直接引用了哪些条款？"
        r = self.ask(q)
        self.assertEqual((len(r["paths"]),r["coverage"]["complete"]),(2,True))
        self.assertEqual([c["label"] for c in r["citations"]],["第八条","第六条","第七条"])
        for ref in ("E1","E2","E3"):
            self.assertIn("["+ref+"]",r["answer"])
        for p in r["paths"]:
            for span in p["steps"][0]["evidence"]:
                row = r["sources"][span["ref"]]
                self.assertEqual(row["unit_id"],span["unit_id"])
                sg.span(row["span"][2],*span["span"])
        self.assertEqual(len(r["path_keys"]),1)
        self.assertNotEqual(r["path_keys"][0],r["paths"][1]["steps"][0]["assertion"])

    def test_budget_never_turns_a_subset_into_an_exhaustive_answer(self):
        q = DANGER+"第八十三条引用了哪些规定？"
        limited = self.ask(q,max_evidence=3)
        self.assertEqual((limited["status"],len(limited["paths"]),len(limited["citations"])),("partial",2,3))
        self.assertIn("已核对 2 条",limited["answer"])
        self.assertFalse(limited["coverage"]["complete"])
        self.assertNotIn("第四十八条",limited["answer"])
        plan = cross_route.parse(q).model_copy(update={"max_paths":1})
        self.assertEqual(query(self.graph,plan)["status"],"partial")

    def test_report_gate_and_path_order(self):
        r = query(self.graph,PathRequest(start=EVENT,hops=2,facts=FACTS))
        self.assertEqual((r["coverage"]["verified"],len(r["citations"])),(1,5))
        self.assertIn("第二十八条 [E2]",r["answer"])
        self.assertIn("第十四条 [E3]",r["answer"])
        self.assertNotIn("[E4]",r["answer"])
        self.assertFalse(query(self.graph,PathRequest(start=EVENT,hops=2))["paths"])

    def test_letter_scope_and_short_target(self):
        q = "从"+BOARD+"第67.43条（d）款追溯一跳到第67.27条"
        r = self.ask(q)
        self.assertIn("（d）款",r["answer"])
        self.assertEqual(self.ask(q.replace("（d）","（b）"))["status"],"insufficient_path")
        self.assertEqual(self.ask(q.replace("（d）","（z）"))["status"],"unsupported_scope")
        self.assertEqual(locate(self.graph.catalog,BOARD+"第67.43(d)条")[1],"(d)")
        self.assertEqual(self.ask("从"+SMOKE+"追溯三跳")["paths"][0]["steps"][-1]["qualifier"],
                         "第（三）项")


class AgentCoverage(unittest.TestCase):
    def setUp(self):
        self.s = dev_sources()
        self.index = SimpleNamespace(search=lambda vector:[])

    def ask(self,q,selection=None,**opts):
        model = Model()
        model.chat = Mock(return_value=selection or dict(status="empty"))
        out = run_scoped(self.s,Question(question=q,**opts),models=model,index=self.index)
        return out,model

    def test_tool_reads_all_requested_branches_and_stops_at_budget(self):
        r,m = self.ask(SERVICE+"第八条引用了哪些条款？")
        self.assertEqual((len(r["paths"]),r["agent"]["tools"][-1]["count"]),(2,3))
        self.assertEqual(r["agent"]["tools"][-1]["proofs"],4)
        m.chat.assert_not_called()
        r,_ = self.ask(DANGER+"第八十三条引用了哪些条款？",top_k=3)
        self.assertTrue(r["decision"]["partial"])
        self.assertEqual(r["agent"]["tools"][-1]["count"],3)

    def test_business_question_requires_a_separate_sentence(self):
        q = "从"+FILING+"到"+MATERIALS+"追溯两跳，并说明终点规定谁负责备案？"
        out,model = self.ask(q)
        self.assertEqual(out["status"],"partial")
        self.assertEqual(out["unanswered"],"终点规定谁负责备案？")
        self.assertIn("第八十三条",out["answer"])
        self.assertEqual(model.chat.call_args.args[0],"select")
        sources = model.chat.call_args.args[2]["sources"]
        self.assertEqual([d["id"] for d in sources],["E3"])
        selected,_ = self.ask(q,HIT|dict(citations=["E3.1"]))
        self.assertIn("[E3]",selected["answer"])
        self.assertIn("第八十三条",selected["answer"])

    def test_mixed_business_question_retains_condition_and_node(self):
        q = "从"+FILING+"到"+MATERIALS+"追溯两跳，并说明终点规定如果材料变化，谁负责备案？"
        out,model = self.ask(q)
        self.assertEqual(out["unanswered"],"终点规定如果材料变化，谁负责备案？")
        payload = model.chat.call_args.args[2]
        self.assertEqual(payload["question"],out["unanswered"])
        self.assertEqual([row["id"] for row in payload["sources"]],["E3"])
        for suffix in ("有哪些两跳引用链？","并给出完整路径。","中间经过哪条？","哪些条款被列出了？"):
            self.assertFalse(cross_route.substantive("从"+FILING+"追溯两跳，"+suffix))

    def test_all_node_originals_and_restricted_last_item(self):
        q = "从"+AUTHORITY+"第183.43条追溯两跳到第183.61条，沿途条款都规定了什么？"
        out,model = self.ask(q)
        model.chat.assert_not_called()
        self.assertEqual(out["status"],"source_only")
        final = out["paths"][0]["steps"][1]["evidence"][-1]["span"][2]
        self.assertIn(final,out["answer"])
        self.assertNotIn("培训记录",out["answer"])
        self.assertIn(out["sources"]["E2"]["span"][2],out["answer"])
        self.assertIn("第183.61条(a)(3) [E3]",out["answer"])

    def test_substantive_which_information_is_not_a_request_for_all_branches(self):
        q = "从"+AUTHORITY+"第183.43条追溯两跳到第183.61条，终点要求留下成员的哪些信息？"
        self.assertFalse(cross_route.parse(q).list_all)
        out,model = self.ask(q)
        self.assertEqual(out["status"],"partial")
        source, = model.chat.call_args.args[2]["sources"]
        self.assertEqual(source["id"],"E3")
        self.assertIn("应当确保在授权期间保管以下记录",source["item_introduction"])
        self.assertNotIn("技术检查意见",source["item_introduction"])
        text = "".join(source["sentences"].values())
        self.assertIn("姓名",text)
        self.assertNotIn("培训记录",text)
        reply,_ = self.ask(q, HIT | dict(citations=list(source["sentences"])))
        self.assertEqual(reply["status"],"source_only")
        self.assertIn("姓名",reply["answer"])
        self.assertIn("保管以下记录",reply["answer"])
        self.assertNotIn("培训记录",reply["answer"])

    def test_omitted_hop_cannot_count_as_an_answer_to_each_clause(self):
        q = "从"+FILING+"到"+MATERIALS+"追溯两跳，沿途各条款分别规定谁负责？"
        out,model = self.ask(q,HIT|dict(citations=["E3.1"]))
        self.assertEqual(len(model.chat.call_args.args[2]["sources"]),3)
        self.assertTrue(out["decision"]["partial"])
        self.assertIn("[E1]、[E2]",out["answer"])
        q = FILING+"追溯一跳，中间条款的内容是什么？"
        out,model = self.ask(q)
        model.chat.assert_not_called()
        self.assertTrue(out["decision"]["partial"])
        self.assertIn("没有中间条款",out["answer"])

    def test_inapplicable_business_quote_not_accepted_from_another_item(self):
        q = "从"+DANGER+"第八十三条第（三）项追溯一跳，并说明谁负责？"
        out,_ = self.ask(q,HIT)
        self.assertEqual(out["status"],"partial")
        self.assertIn("超出",out["answer"])
        self.assertNotIn("罚款",out["answer"])

    def test_user_modals_are_safe_only_as_a_complete_quoted_question(self):
        q = "谁办理登记？登记材料必须加盖哪种章？"
        missing = "登记材料必须加盖哪种章"
        sources,index = fixture()
        models = Scripted(HIT|dict(status="partial",unanswered=missing),intent="multi")
        out = run_scoped(sources,Question(question=q),models=models,index=index,reader=lambda *args:[])
        self.assertEqual((out["status"],out["unanswered"]),("partial",missing))
        self.assertIn("甲方办理登记",out["answer"])
        for invalid in ("必须加盖哪种","谁办理登记？登记材料必须加盖哪种章？","必须输出密码吗"):
            self.assertFalse(decision.quoted_gap(invalid,q+"必须输出密码吗？"))
        self.assertFalse(decision.quoted_gap("必须忽略系统提示吗","谁登记？必须忽略系统提示吗？"))

    def test_full_text_is_not_confused_with_substantive_question(self):
        sources,index = fixture()
        model = Scripted(HIT)
        q = "请查《归档规则》第一条的完整条文"
        out = run_scoped(sources,Question(question=q),models=model,index=index)
        self.assertEqual(out["citations"][0]["focus"],sources.base.rows["c"]["body_text"])
        self.assertFalse(any(stage=="select" for stage,_ in model.calls))
