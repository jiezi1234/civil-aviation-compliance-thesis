"""Publication constraints survive dialogue, lexical lookup and route selection."""

from collections import defaultdict
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from check_agent_decision import HIT, Scripted, fixture
from check_agent_conditions import data
from qa_dev import clarification, contrasts, cross_route, dialogue, documents, local_lookup
from qa_dev.cross_index import article
from qa_dev.facts import Turn
from qa_dev.flow import Question, run_scoped

TITLE = "民航检测仪器管理办法"
QUERY = "请给我《" + TITLE + "》第一条原文"
DECISION = "交通运输部关于修改《" + TITLE + "》的决定"
DATES = dict(p="2016-01-08", q="2024-12-25", r="2023-01-01")


def setup():
    sources, index = fixture()
    rows = sources.base.rows
    rows["a"].update(title=TITLE, source_id="p", catalog_code="CCAR-700-R1", doc_version_id="p0")
    rows["b"].update(title=TITLE, source_id="q", catalog_code="CCAR-700-R2", doc_version_id="q0")
    rows["c"].update(title=TITLE, source_id="q", catalog_code="CCAR-700-R2", doc_version_id="q1")
    rows["d"] = dict(
        rows["a"], unit_id="d", title=DECISION, source_id="r", catalog_code="AP-000-R3", doc_version_id="r0"
    )
    prepare(sources.base)
    return sources, index


def prepare(base, dates=DATES):
    base.addresses = defaultdict(list)
    for uid, r in base.rows.items():
        base.addresses[r["title"], article(r["label"])].append(uid)
    base.titles = {t for t, _ in base.addresses}
    with patch.object(documents, "listed_dates", return_value=dates):
        base.directory = documents.Directory(base)


class Dialogue(unittest.TestCase):
    def setUp(self):
        self.sources, self.index = setup()
        self.ctx = {}
        self.revision = 0
        self.model = Scripted(*[HIT] * 12)

    def run_agent(self, request, **kwargs):
        return run_scoped(
            self.sources, request, models=self.model, index=self.index, reader=lambda *a: [], **kwargs
        )

    def say(self, text, **kwargs):
        self.ctx, out = dialogue.transition(
            self.sources,
            self.ctx,
            Turn(revision=self.revision, message=text, **kwargs),
            self.run_agent,
            agent=self.run_agent,
        )
        self.revision += 1
        return out

    def test_one_publication_many_carriers(self):
        self.assertEqual(len(self.sources.base.directory.publications), 3)
        out = self.say("《" + TITLE + "》第二条原文")
        self.assertEqual(out["decision"]["reason"], "ambiguous_version")
        self.assertEqual(len(out["clarification"]["options"]), 2)
        self.assertNotIn("citations", out["clarification"])
        self.assertEqual(self.say("2016")["decision"]["reason"], "document_not_found")
        self.assertFalse(self.model.calls)

    def test_version_click_year_date_code_or_ordinal_then_correct(self):
        for value in (
            "选择2024年那一版",
            "2024年12月25日",
            "2024-12-25",
            "Ｒ２",
            "第二个",
            "ccar－700－r2",
            None,
        ):
            with self.subTest(value=value):
                out = self.say(QUERY, action="new")
                self.assertFalse(out["agent"]["tools"])
                key = value or out["clarification"]["options"][1]
                current = self.say(key)
                self.assertEqual([c["unit_id"] for c in current["citations"]], ["c"])
                self.assertEqual(current["document_info"]["E1"]["code"], "CCAR-700-R2")
                changed = self.say("换成2016年版")
                self.assertEqual([c["unit_id"] for c in changed["citations"]], ["a"])
                self.assertEqual([c["unit_id"] for c in self.ctx["refs"]], ["a"])
        self.assertFalse(self.model.calls)

    def test_unknown_mistake_and_correction(self):
        self.say(QUERY)
        for text, reason in [
            ("最新的", "unverified_version"),
            ("2018", "version_not_found"),
            ("不太确定", "unresolved_scope"),
            ("R9", "version_not_found"),
        ]:
            out = self.say(text)
            self.assertEqual(out["decision"]["reason"], reason)
            self.assertFalse(out["citations"] or self.ctx.get("refs"))
        self.assertEqual(self.say("R1")["citations"][0]["unit_id"], "a")

    def test_supply_file_after_number_then_year(self):
        for name in (
            "是《" + TITLE + "》里的。",
            "我说的是《" + TITLE + "》。",
            "就查《" + TITLE + "》。",
            "查《" + TITLE + "》这份。",
        ):
            self.assertEqual(
                self.say("想看第一条的完整表述。", action="new")["clarification"]["slot"], "document"
            )
            self.assertEqual(self.say(name)["clarification"]["slot"], "version")
            self.assertEqual(self.say("2016年版")["citations"][0]["unit_id"], "a")
        self.assertFalse(self.model.calls)

    def test_code_and_title_in_reply(self):
        for value in ("CCAR-700-R2", "《" + TITLE + "》2024年版", "我查的是《" + TITLE + "》（CCAR-700-R2）"):
            self.say("第一条原文可以复制给我吗？", action="new")
            self.assertEqual(self.say(value)["citations"][0]["unit_id"], "c")
        self.assertFalse(self.model.calls)

    def test_explicit_replacement_and_source_turn(self):
        self.say(QUERY)
        self.assertEqual(self.say("《归档规则》第一条原文")["decision"]["reason"], "document_not_found")
        self.say(QUERY, action="new")
        self.say("CCAR-700-R1")
        self.assertEqual(self.say("看E1原文")["citations"][0]["unit_id"], "a")

    def test_reference_in_background_does_not_trigger_graph(self):
        out = self.say("2024年申请材料中引用了《" + TITLE + "》第一条，想看原文。")
        self.assertEqual(out["clarification"]["slot"], "version")
        self.assertEqual(self.say("2016年版")["citations"][0]["unit_id"], "a")
        self.assertFalse(self.model.calls)

    def test_check_implicit_publication_after_selection(self):
        out = self.say("检测仪器登记由哪方办理？")
        self.assertEqual(out["decision"]["reason"], "ambiguous_version")
        self.assertFalse(out["citations"] or self.ctx.get("refs"))
        self.assertEqual(self.say("2016")["citations"][0]["unit_id"], "a")

    def test_identity_collisions_are_not_source_disagreement(self):
        for query, reason in [
            ("《" + TITLE + "》（AP-000-R3）第一条原文", "conflicting_identity"),
            ("《" + TITLE + "》2016版（CCAR-700-R2）第一条原文", "conflicting_identity"),
            ("CCAR-700-R10 第一条全文", "document_not_found"),
            ("最新版" + QUERY, "unverified_version"),
            ("《" + TITLE + "》第一条比较2016年和2024年版", "multiple_addresses"),
            ("《" + TITLE + "》不要2016版第一条全文", "multiple_addresses"),
        ]:
            out = self.say(query, action="new")
            self.assertEqual(out["decision"]["reason"], reason)
            self.assertFalse(out["citations"] or out["agent"]["tools"])
        self.assertFalse(self.model.calls)

    def test_deceptive_identifiers_cannot_grant_access(self):
        for arg in ("_publication", "source_id", "publication", "doc_version_id"):
            with self.assertRaises(ValidationError):
                Question(question=QUERY, **{arg: "q"})
        result = self.sources.base.directory.locate(QUERY, "r")
        self.assertEqual(result.state, "conflicting_identity")
        self.assertFalse(result.uids)

    def test_exact_unquoted_title_without_label_and_inner_title(self):
        d = self.sources.base.directory
        self.assertEqual(d.locate(TITLE + "对材料有什么要求？").pending["slot"], "version")
        self.assertEqual(d.locate("按" + DECISION + "第一条原文").uids, ["d"])
        self.assertEqual(d.locate(QUERY).pending["slot"], "version")
        self.assertEqual(d.locate("《检测仪器管理办法》第一条").state, "empty")
        self.assertFalse(
            local_lookup.original_request("《" + TITLE + "》第一条原文如何规定金额？", self.sources.base)
        )
        self.assertFalse(
            local_lookup.original_request("《" + TITLE + "》第一条原文有收费金额吗？", self.sources.base)
        )

    def test_amendment_is_not_the_inner_title(self):
        base = self.sources.base
        base.rows = {"d": base.rows["d"]}
        prepare(base)
        out = self.say(QUERY)
        self.assertEqual(out["clarification"]["options"], ["《" + DECISION + "》"])
        self.assertFalse(out["citations"])
        self.assertEqual(self.say("查修改决定")["citations"][0]["unit_id"], "d")

    def test_alias_title_and_effective_day_beat_an_incidental_year(self):
        base = self.sources.base
        base.rows["a"]["title"] = "中华人民共和国民用航空法(2021年版)"
        base.rows["c"]["title"] = "中华人民共和国民用航空法(2026年7月1日起施行)"
        prepare(base)
        for q in (
            "民航法2026版第一条",
            "《民航法（2026年7月1日起施行）》第一条",
            "《民用航空法》2026年07月01日的版本第一条",
        ):
            self.assertEqual(base.match_address(q), (["c"], None))
        self.assertEqual(base.match_address("《民航法》2026年7月2日起施行的版本第一条"), ([], "empty"))
        self.assertEqual(base.match_address("2021年乘机时适用《民航法》第一条吗"), ([], "clarify"))

    def test_reprint_with_different_whitespace_and_content(self):
        base = self.sources.base
        original = base.rows["a"]
        copy = base.rows["c"]
        copy.update(catalog_code=original["catalog_code"], body_text=original["body_text"] + "\n")
        base.rows["b"]["catalog_code"] = original["catalog_code"]
        prepare(base, DATES | {"q": DATES["p"]})
        self.assertEqual(base.match_address(QUERY), (["a"], None))
        self.assertEqual(base.directory.information("a", "第一条")["copies"], 2)
        original["body_text"] = "数值为10⁸。"
        copy["body_text"] = "数值为108。"
        prepare(base, DATES | {"q": DATES["p"]})
        out = self.say(QUERY)
        self.assertEqual(out["decision"]["reason"], "conflicting_sources")
        self.assertFalse(out["citations"] or self.model.calls or out.get("source_variants"))
        prepare(base, {})
        self.assertEqual(base.match_address(QUERY), ([], "indistinguishable_sources"))

    def test_graph_start_and_short_endpoint_are_bound_to_same_publication(self):
        base = self.sources.base
        cat = SimpleNamespace(titles=base.addresses, members=set(base.rows))

        def resolve(text, source=None):
            path = cross_route.parse(text, base=base)
            return cross_route.bind_publication(path, text, source, base.directory, cat)

        question = "《" + TITLE + "》第一条直接引用了第二条吗？"
        self.assertEqual(resolve(question)[1]["slot"], "version")
        self.assertEqual(resolve(question, "p")[1], "empty")
        path, error = resolve(question, "q")
        self.assertIsNone(error)
        self.assertEqual(path.start, "c")
        for name in [
            "ccar-700-r2 ",
            "《" + TITLE + "》（ＣＣＡＲ－７００－Ｒ２）",
            "《" + TITLE + "》2024年版",
        ]:
            path, error = resolve(name + "第一条直接引用了哪些条款？")
            self.assertIsNone(error)
            self.assertEqual(path.start, "c")
        cat.members.remove("c")
        self.assertEqual(resolve(question, "q")[1], "insufficient_path")


class BusinessProofs(unittest.TestCase):
    def test_process_actor_needs_scope_but_already_given_scope_does_not(self):
        q = "我办理机场货物运输许可批准时，想问哪个单位负责？"
        text = "机场货物运输许可由甲单位批准。乙机构负责组织办理机场货物运输许可批准的具体事宜。"
        p = contrasts.discover(q, data(text))
        self.assertEqual(clarification.resolve(p, "组织办理的具体事宜"), ("refine", p["options"][1]))
        self.assertIsNone(contrasts.discover("只问组织办理。" + q, data(text)))

    def test_location_option_is_backed_by_two_different_bounds(self):
        q = "我们机场标志的字高至少要多少厘米？"
        text = "机场标志在航站楼上每个字的字高不小于50厘米，廊桥、外墙上每个字的字高不小于30厘米。"
        p = contrasts.discover(q, data(text))
        self.assertEqual(clarification.resolve(p, "廊桥"), ("refine", p["options"][1]))
        self.assertIsNone(contrasts.discover("我说的是廊桥。" + q, data(text)))
        self.assertIsNone(contrasts.discover(q, data(text.replace("30", "50"))))


if __name__ == "__main__":
    unittest.main()
