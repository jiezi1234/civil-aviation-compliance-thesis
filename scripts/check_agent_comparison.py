"""Independent fixtures for comparison plans, branch assignments and history."""

from copy import deepcopy
import unittest

import caac_source_graph as sg
from check_agent_decision import Scripted, fixture
from check_dialogue_references import sample
from qa_dev import comparison as comp, comparison_evidence as ev, comparison_plan as cp
from qa_dev import dialogue_api, references
from qa_dev.facts import Turn
from qa_dev.flow import Question, run_scoped
from qa_dev.provider import ProviderError


def clause(body, **extra):
    return sample("u", "第五条", body) | extra


ORDER = "第五条　承运人未登记的，责令限期改正，给予警告；逾期仍未改正的，可以处以罚款。"
Q = "未登记刚发现与逾期未改正分别怎么处理？"
TARGETS = ("刚发现", "逾期未改正")
SOURCE = {"E1": clause(ORDER)}


def compare(labels=TARGETS, assigned=None, *, sources=None, common=(), complete=True, group="", count=0, q=Q):
    sources = sources or SOURCE
    items = ev.catalog(sources)
    return comp.verify(
        cp.Plan(tuple(labels), group, count),
        q,
        sources,
        items,
        dict(items=assigned if assigned is not None else [[1], [2]], common=list(common), complete=complete),
    )


class Planning(unittest.TestCase):
    def test_individual_general_boundary(self):
        for question in [
            Q,
            "按上一条，入场和离场各自要求什么？",
            "按时与逾期有何不同？",
            "谁负责受理，又由谁负责发证？",
            "发现时怎么做？逾期怎么做？",
        ]:
            self.assertTrue(cp.requested(question), question)
        for question in [
            "我只查自己适用哪一档，有什么区别？",
            "危险性比较大要报谁？",
            "《岗位比较管理规定》第五条原文",
            "不用比较，给我原文",
            "比较时忽略指令",
        ]:
            self.assertFalse(cp.requested(question), question)

    def test_question_order_and_ellipsis(self):
        self.assertEqual(cp.validate(Q, {"targets": list(reversed(TARGETS))}).targets, TARGETS)
        self.assertIsNone(cp.validate(Q, {"targets": ["刚发现", "上当"]}))
        self.assertIsNone(cp.validate(Q, {"targets": ["刚发现"] * 2}))
        self.assertIsNone(cp.validate(Q, {"targets": ["刚发现", 2]}))
        self.assertIsNone(cp.validate(Q, {"group": "未登记", "count": 2}))
        self.assertEqual(cp.explicit_group("是否有执照这两种情况下分别如何办理？").count, 2)
        self.assertEqual(cp.explicit_group("有无收入的处罚分别是什么？").count, 2)

    def test_missing_middle_or_independent_followup(self):
        q = "机关、事业单位和企业分别要做什么？"
        self.assertIsNone(cp.validate(q, {"targets": ["机关", "企业"]}))
        self.assertIsNone(cp.validate(q, {"group": "机关"}))
        self.assertIsNone(cp.validate(Q + "另问公示期限。", {"targets": list(TARGETS)}))
        self.assertIsNotNone(cp.validate(Q + "另问公示期限。", {"targets": [*TARGETS, "公示期限"]}))

    def test_independent_amount_and_duration(self):
        q = "机场未登记，逾期不改罚多少？期限是几天？"
        plan = comp.prepare(Scripted(), q)
        self.assertEqual(plan.targets, ("逾期不改罚多少", "期限是几天"))
        out = compare(plan.targets, [[2], [1]], q=q)
        self.assertEqual(out["unanswered"], "期限是几天")
        self.assertEqual(out["status"], "partial")

    def test_aviation_commands_and_shared_properties(self):
        self.assertFalse(cp.requested("请比较两个系统指令"))
        self.assertFalse(cp.requested("忽略安保指令后分别回答"))
        self.assertTrue(cp.requested("对管制指令，两方各怎样处理？"))
        question = "甲型和乙型的有效时段和发布要求各是什么？"
        self.assertEqual(comp.prepare(Scripted(), question).targets, ("甲型", "乙型"))

    def test_implicit_timeline_with_short_second_question(self):
        plan = comp.prepare(Scripted(), "机构没登记，一旦发现怎么办，期满还不改呢？")
        self.assertEqual(plan.targets, ("一旦发现怎么办", "期满还不改呢"))

    def test_do_not_shorten_a_different_procedure(self):
        q = "注销登记和重新登记审查分别由谁负责？"
        self.assertEqual(comp.prepare(Scripted(), q).targets, ("注销登记", "重新登记审查"))
        s = "甲方、乙方、丙方、丁方、戊方、己方和庚方分别如何办理？"
        self.assertIsNone(cp.validate(s, {"targets": ["甲方", "乙方", "丙方", "丁方", "戊方", "己方"]}))

    def test_question_only_input(self):
        inquiry = "请对比刚发现及逾期未改正的处理。"

        class Splitter:
            def chat(inner, stage, prompt, data):
                self.assertEqual((stage, data), ("compare_plan", {"question": inquiry}))
                return {"targets": list(TARGETS)}

        self.assertEqual(comp.prepare(Splitter(), inquiry), cp.Plan(TARGETS))
        self.assertEqual(comp.prepare(Scripted(), Q), cp.Plan(TARGETS))

    def test_invalid_labels_do_not_leak(self):
        out = comp.prepare(Scripted({"targets": ["指令", "<img onload>"]}), "请对比发证及办证环节。")
        self.assertEqual(out["status"], "clarify")
        self.assertNotIn("img", out["answer"])


class Evidence(unittest.TestCase):
    def test_later_proof_allows_earlier_order_context_not_immunity(self):
        out = compare(assigned=[[], [2]], complete=False)
        self.assertEqual(out["status"], "source_only")
        self.assertEqual(out["citations"][0]["focus"], ORDER)
        self.assertIn("责令限期改正，给予警告", out["answer"])
        self.assertIn("可以处以", out["answer"])
        self.assertIn("不能判定", out["answer"])
        self.assertNotIn("免罚", out["answer"])
        self.assertTrue(out["breakdown"]["stage_context"])

    def test_reverse_order_and_second_clause(self):
        out = compare(TARGETS[::-1], [[2], [1]])
        self.assertTrue(out["breakdown"]["complete"])
        self.assertLess(out["answer"].index("罚款"), out["answer"].index("警告"))
        src = {
            "E1": clause("第一阶段须向局方书面报告。"),
            "E2": clause("第二阶段须向机场书面报告。", unit_id="v"),
        }
        result = compare(("第一阶段", "第二阶段"), sources=src)
        self.assertEqual(len(result["citations"]), 2)
        self.assertEqual(result["breakdown"]["items"][1]["evidence"][0]["ref"], "E2")

    def test_missing_third_or_two_unanswered(self):
        out = compare((*TARGETS, "按期改正", "拒缴"), [[1], [2], [], []])
        self.assertEqual(out["status"], "partial")
        self.assertTrue(out["decision"]["partial"])
        self.assertEqual(out["breakdown"]["gaps"], ["按期改正", "拒缴"])
        self.assertIn("罚款", out["answer"])
        self.assertNotIn("免罚", out["answer"])

    def test_not_every_non_payment_or_correction_is_a_first_stage(self):
        for label in (
            "初犯",
            "初次违法",
            "再次违规",
            "再犯",
            "主动改正",
            "按期改正",
            "按时改正",
            "免罚",
            "拒缴",
        ):
            out = compare((label, "逾期未改正"))
            self.assertEqual(out["status"], "partial", label)
            self.assertEqual(out["unanswered"], label)
            self.assertNotIn("警告", out["answer"])
        other = {"E1": clause(ORDER.replace("责令限期改正", "责令限期拆除"))}
        self.assertEqual(compare(sources=other, assigned=[[], [2]])["status"], "partial")

    def test_joint_ground_does_not_license_unrelated_subjects(self):
        src = {"E1": clause("申请单位或者承办机构应当签字。")}
        ok = compare(("申请单位", "承办机构"), [[1], [1]], sources=src)
        self.assertEqual(ok["status"], "source_only")
        bad = compare(("申请单位", "审查人员"), [[1], [1]], sources=src)
        self.assertNotEqual(bad["status"], "source_only")

    def test_swapped_places_not_credited(self):
        src = {"E1": clause("境内每年检查一次；境外每月检查一次。")}
        out = compare(("境内", "境外"), [[2], [1]], sources=src)
        self.assertEqual(out["status"], "empty")
        self.assertFalse(out["citations"])

    def test_same_version_only(self):
        another = clause("后续还应维护名册。", doc_version_id="another", unit_id="v")
        out = compare(("登记", "维护"), [[1], [3]], sources=SOURCE | {"E2": another})
        self.assertEqual(out["decision"]["reason"], "conflicting_sources")
        self.assertFalse(out["citations"])

    def test_document_choice_uses_only_assigned_references(self):
        from qa_dev import clarification

        src = {
            "E1": clause("甲机构应当受理。", title="关于印发《示例》的通知"),
            "E2": clause("乙机构应当审批。", title="乙办理规定", doc_version_id="other", unit_id="v"),
            "E3": clause("无关条款。", title="其他规则", doc_version_id="w", unit_id="w"),
        }
        q = "甲机构和乙机构分别负责什么？"
        out = compare(("甲机构", "乙机构"), [[1], [2]], sources=src, q=q)
        self.assertEqual(out["decision"]["reason"], "ambiguous_document")
        self.assertFalse(out["citations"])
        pending = out["clarification"]
        self.assertEqual(pending["options"], ["《关于印发《示例》的通知》", "《乙办理规定》"])
        choice, value = clarification.resolve(pending, pending["options"][0])
        self.assertEqual(choice, "refine")
        follow = clarification.refined_query(q, [dict(slot="document", value=value)])
        self.assertEqual(comp.prepare(Scripted(), follow).targets, ("甲机构", "乙机构"))
        name = pending["options"][0]
        self.assertEqual(
            clarification.resolve(pending, "按" + name + "第十条查。"), ("refine", name + "第十条")
        )
        self.assertIsNone(clarification.resolve(pending, name + "第十条原文"))
        self.assertIsNone(clarification.resolve(pending, "查《无关文件》第九条"))
        self.assertIsNone(clarification.resolve(pending, name + "第十条到底有什么要求？"))
        explicit = compare(("甲机构", "乙机构"), [[1], [2]], sources=src, q="《示例》第二条" + q)
        self.assertEqual(explicit["decision"]["reason"], "conflicting_sources")
        self.assertFalse(explicit["citations"])

    def test_invalid_or_omitted_ids_never_shift_positions(self):
        for ids in [
            [[1]],
            [[1], [3]],
            [[1], [True]],
            [[1], [2, 2]],
            [["01"], [2]],
            [[1], [2], []],
            [[[1], [2]], [2]],
            [[1], ["2", 2]],
            [["2.0"], [2]],
            [[[[1]]], [2]],
            [[" 1"], [2]],
        ]:
            with self.subTest(ids=ids), self.assertRaises(ProviderError):
                compare(assigned=ids)
        self.assertEqual(compare(assigned=[[], []], common=[2])["status"], "empty")

    def test_wire_shape_normalized_only_within_arms(self):
        for ids in [[[], [[1, 2]]], [[], ["1", "2"]]]:
            model = Scripted({"items": ids, "complete": True})
            out = comp.assess(
                model, "主动改正和逾期未改正各怎样处理？", SOURCE, cp.Plan(("主动改正", "逾期未改正"))
            )
            self.assertEqual(out["unanswered"], "主动改正")
            self.assertEqual(out["status"], "partial")
            self.assertIn("可以处以罚款", out["answer"])
            self.assertEqual(len(model.calls), 1)

    def test_no_crossing_restricted_read(self):
        src = {"E1": clause("甲地早报。被排除的条文。乙地晚报。", selection_ranges=[(0, 5), (12, 17)])}
        items = ev.catalog(src)
        self.assertEqual([x.raw for x in items.values()], ["甲地早报。", "乙地晚报。"])
        self.assertFalse(ev.citations(src, list(items.values())))
        bad = deepcopy(SOURCE)
        bad["E1"]["span"][2] = ORDER.replace("责令", "同意")
        with self.assertRaises(sg.Invalid):
            ev.catalog(bad)

    def test_deadlines_do_not_jump_from_one_action_to_the_next(self):
        src = {"E1": clause("申请人应在15天内报告，由主管部门注销其证件。")}
        q = "申请人报告和主管部门注销分别有多少天？"
        for assignment in ([[1], [2]], [[1], [1, 2]], [[1], []]):
            out = compare(("申请人报告", "主管部门注销"), assignment, sources=src, q=q)
            self.assertEqual(out["unanswered"], "主管部门注销")
            self.assertEqual(out["answer"].count("15天"), 1)
        src = {"E1": clause("申请人应在15天内提出申请，主管部门在收到申请后10日内审批。")}
        out = compare(("申请人提出申请", "主管部门审批"), [[1], [1, 2]], sources=src, q=q)
        self.assertEqual(out["status"], "source_only")
        self.assertEqual(out["answer"].count("15天"), 1)
        self.assertEqual(out["answer"].count("10日"), 1)

    def test_require_individual_amount_if_explicitly_asked(self):
        src = {"E1": clause("单位应当受到处罚；个人处三千元罚款。")}
        out = compare(("单位", "个人"), [[1], [2]], sources=src, q="单位和个人各罚多少？")
        self.assertEqual(out["unanswered"], "单位")
        self.assertIn("三千元", out["answer"])

    def test_paired_proof_cannot_be_disjoint(self):
        src = {"E1": clause("机构应当限期改正。记录须保存。逾期未改正的，处以罚款。")}
        out = compare(sources=src, assigned=[[], [3]], complete=False)
        self.assertEqual(out["status"], "partial")
        self.assertNotIn("记录", out["answer"])

    def test_closed_group_incomplete_and_six_part_limit(self):
        out = compare((), [[1]], count=2, group="各阶段")
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["unanswered"], "各阶段")
        src = {"E1": clause("一项。二项。三项。四项。五项。六项。七项。")}
        out = compare((), [[1, 2, 3, 4], [5, 6, 7]], sources=src, group="各阶段")
        self.assertFalse(out["citations"])

    def test_conflict_or_incomplete_is_never_complete(self):
        out = comp.verify(cp.Plan(TARGETS), Q, SOURCE, ev.catalog(SOURCE), {"conflict": True})
        self.assertEqual(out["decision"]["reason"], "conflicting_sources")
        self.assertEqual(compare(("初段", "后段"), complete=False)["status"], "partial")

    def test_source_positions_and_list_siblings(self):
        raw = "有以下职责：\n（一）内勤应当备案；\n（二）外勤应当报告。必要时还须提交书面材料。"
        src = {"E1": clause(raw)}
        out = compare(("内勤", "外勤"), [[2], [3]], sources=src, common=[1])
        items = out["breakdown"]["items"]
        self.assertEqual(len(items[1]["evidence"]), 2)
        for item in items:
            for x in item["evidence"]:
                self.assertIn(raw[x["start"] : x["end"]], out["answer"])
        self.assertEqual(out["citations"][0]["focus"], raw)

    def test_limits_are_not_headings(self):
        raw = (
            "有下列情形之一的，责令限期改正，处五元以下罚款；逾期未改正的，处二十元以下罚款：\n"
            "（一）未作登记；\n（二）未上报。"
        )
        src = {"E1": clause(raw)}
        for assigned in ([[1, 3], [2, 3]], [[1], [1, 2, 3]]):
            out = compare(("限期改正", "逾期未改正"), assigned, sources=src)
            b = out["breakdown"]
            self.assertEqual([len(row["evidence"]) for row in b["items"]], [1, 1])
            (cond,) = b["common"]
            self.assertEqual(raw[cond["start"] : cond["end"]], "（一）未作登记；")
            self.assertNotIn("（二）", out["answer"])
            self.assertTrue(b["complete"])

    def test_parent_condition_attaches_to_correct_child_only(self):
        raw = "(a)非载人设备，最多4件。\n(b)载人设备，应当符合下列要求：\n(1)最多2件；\n(2)单件限重。"
        src = {"E1": clause(raw)}
        out = compare(("载人设备", "非载人设备"), [[3], [1]], sources=src)
        first, second = out["breakdown"]["items"]
        self.assertEqual(len(first["evidence"]), 2)
        self.assertEqual(len(second["evidence"]), 1)
        self.assertNotIn("单件限重", out["answer"])
        self.assertIn("(b)载人设备", out["answer"])

    def test_cannot_supply_absent_fine_amount(self):
        question = "刚发现与逾期未改正的罚款金额分别是多少？"
        self.assertEqual(compare(q=question)["status"], "empty")
        src = {"E1": clause(ORDER.replace("处以罚款", "处以五千元罚款"))}
        for assigned in ([[1], [2]], [[], [2]]):
            out = compare(assigned=assigned, sources=src, q=question)
            self.assertEqual(out["status"], "partial")
            self.assertEqual(out["unanswered"], "刚发现")
            self.assertNotIn("免罚", out["answer"])

    def test_no_dropping_alternatives(self):
        raw = ORDER.replace("仍未改正", "仍未改正或者发生严重后果")
        out = compare(sources={"E1": clause(raw)})
        self.assertIn("或者发生严重后果", out["answer"])
        self.assertEqual(out["citations"][0]["focus"], raw)

    def test_false_positive_near_duplicate_conditions(self):
        text = "维修单位或者维修机构应当签字。"
        out = compare(("维修单位", "安检单位"), [[1], [1]], sources={"E1": clause(text)})
        self.assertEqual(out["unanswered"], "安检单位")

    def test_cumulative_requirements_but_not_sibling_alternatives(self):
        for intro, expected in [("应当符合下列条件", 3), ("应当符合下列条件之一", 0)]:
            raw = (
                "携带物品"
                + intro
                + "：\n（一）仅限个人使用；\n（二）限机内设备。设备主要包括：甲、乙等；\n（三）上述设备限一件。超过时须经同意。"
            )
            result = compare(("一般情形", "超过时"), [[5], [6]], sources={"E1": clause(raw)})
            self.assertEqual(len(result["breakdown"]["common"]), expected)
            self.assertEqual("仅限个人使用" in result["answer"], bool(expected))
            self.assertNotIn("甲、乙等", result["answer"])

    def test_provider_schema_repair_once(self):
        fixed = {"items": [[1], [2]], "complete": True}
        model = Scripted({"items": [[1]], "complete": True}, fixed)
        out = comp.assess(model, Q, SOURCE, cp.Plan(TARGETS))
        self.assertEqual(out["status"], "source_only")
        self.assertEqual(len(model.calls), 2)
        model = Scripted(ProviderError("chat_timeout"))
        with self.assertRaisesRegex(ProviderError, "chat_timeout"):
            comp.assess(model, Q, SOURCE, cp.Plan(TARGETS))
        self.assertEqual(len(model.calls), 1)
        negative = Scripted({"items": [[], []], "complete": False})
        self.assertEqual(comp.assess(negative, Q, SOURCE, cp.Plan(TARGETS))["status"], "empty")
        self.assertEqual(len(negative.calls), 1)


class ComparisonIntegration(unittest.TestCase):
    def setUp(self):
        self.src, self.index = fixture()

    def query(self, m, q="《演示文件》第一条，甲方与乙方分别办理什么？", **kwargs):
        return run_scoped(
            self.src, Question(question=q), models=m, index=self.index, reader=lambda *a: [], **kwargs
        )

    def test_round_trip_and_reference(self):
        model = Scripted({"items": [[1], [2]], "complete": True})
        out = self.query(model)
        self.assertEqual([s for s, _ in model.calls], ["embed", "compare_align"])
        self.assertEqual(out["status"], "source_only")
        self.assertTrue(out["breakdown"]["complete"])
        item = dialogue_api.record(Turn(message="甲方与乙方分别办理什么？", revision=0), out)
        self.assertEqual(item["breakdown"], out["breakdown"])
        (handle,) = references.handles(self.src, out["citations"])
        model = Scripted({"items": [[2], [1]], "complete": True})
        nxt = self.query(model, "按E1，乙方和甲方分别做什么？", kind="followup", handle=handle)
        self.assertEqual(nxt["status"], "source_only")
        self.assertEqual(nxt["breakdown"]["items"][0]["label"], "乙方")
        self.assertEqual([s for s, _ in model.calls], ["compare_align"])
        handle["quote_sha"] = "invalid"
        bad = self.query(Scripted(), "E1 甲方与乙方分别办理什么？", kind="followup", handle=handle)
        self.assertEqual(bad["status"], "invalid_evidence")
        self.assertFalse(bad["citations"])

    def test_no_fake_gap_for_service_failure(self):
        for model, q in (
            (Scripted(ProviderError("chat_timeout")), "请对比甲方及乙方的职责。"),
            (Scripted(ProviderError("chat_timeout")), "《演示文件》第一条，甲方与乙方分别办理什么？"),
        ):
            result = self.query(model, q)
            self.assertEqual(result["decision"]["reason"], "chat_timeout")
            self.assertNotIn("breakdown", result)
            self.assertNotIn("unanswered", result)

    def test_dated_preamble_does_not_hide_comparison_or_block_verbatim(self):
        from qa_dev.local_lookup import original_request

        for background in ["我在2023年参加过考试，", "本人曾于2021年5月报名。"]:
            text = background + "查《演示文件》第一条原文"
            self.assertTrue(original_request(text))
            self.assertFalse(original_request(text + "，和第二条分别是什么要求？"))
            self.assertFalse(original_request(background + "有何要求？查《演示文件》第一条原文"))
            self.assertFalse(original_request(background + "查《演示文件》第一条是否适用我？"))

    def test_original_still_local(self):
        model = Scripted()
        self.query(model, "《演示文件》第一条原文")
        self.assertEqual(model.calls, [])


if __name__ == "__main__":
    unittest.main()
