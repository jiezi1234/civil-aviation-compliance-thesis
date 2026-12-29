"""Tool rejections are auditable without retaining raw proposals or changing the evidence decision."""
import json
import unittest
from unittest.mock import Mock

from check_agent_decision import fixture
from check_agent_api import response, tool_call
from check_agent_flow import Model, ask_for
from check_dialogue_reports import dev_sources
from qa_dev.agent import FIND, GET, LOOKUP, SEARCH
from qa_dev.agent_planner import Action, Planner
from qa_dev.agent_tools import Toolset
from qa_dev.dialogue_api import record
from qa_dev.facts import Turn
from qa_dev.flow import Question, run_scoped
from qa_dev.provider import Models, ProviderError


QUESTION = "谁办理登记？"
PRIVATE = "不应出现在诊断中的内容"


class Proposed(Model):
    def __init__(self, proposal, selection):
        super().__init__(proposal,lambda obs:ask_for(GET,clause_version_ids=["a"]))
        self.selection = selection

    def chat(self,stage,*args):
        if stage=="parse":
            return dict(intent="actor",terms=["登记"])
        return self.selection


class Diagnostics(unittest.TestCase):
    def setUp(self):
        self.sources,self.index = fixture()
        self.q = Question(question=QUESTION)
        self.tools = Toolset(self.sources,self.index,{},None,self.q)

    def answer(self,proposal,*,empty=False):
        selection = dict(status="empty") if empty else dict(status="found",citations=["E1.1"])
        model = Proposed(proposal,selection)
        out = run_scoped(self.sources,self.q,index=self.index,models=model,reader=lambda *args:[])
        item = record(Turn(message=QUESTION,revision=0),out)
        self.assertNotIn(PRIVATE,json.dumps([out,item],ensure_ascii=False))
        saved = item["agent"]["tools"]
        self.assertEqual(saved[0]["candidate_ids"],["a","b","c"])
        for step,live in zip(saved,out["agent"]["tools"],strict=True):
            for key in ("diagnostic","guard_detail","replaces","entity_matches","candidate_ids"):
                self.assertEqual(step.get(key),live.get(key))
        return out,saved

    def test_dispatch_schema_and_permission_categories_are_distinct(self):
        for name,args,expected in (
             ("unknown"+PRIVATE,{},"tool_not_allowed"),
             (LOOKUP,[],"arguments_not_object"),
             (LOOKUP,{},"missing_field"),
             (LOOKUP,dict(mentions=[PRIVATE],**{PRIVATE:1}),"unexpected_field"),
             (LOOKUP,dict(mentions=[PRIVATE],entity_types=[PRIVATE]),"invalid_choice"),
             (GET,dict(clause_version_ids=[PRIVATE,PRIVATE]),"invalid_combination"),
             (LOOKUP,dict(mentions=[]),"out_of_range"),
             (LOOKUP,dict(mentions=PRIVATE),"wrong_type"),
             (SEARCH,dict(query=PRIVATE),"query_changed")):
            with self.subTest(expected=expected):
                t = Toolset(self.sources,self.index,{},None,self.q)
                result = t.invoke(name,args)
                self.assertEqual(result["status"],"invalid_args")
                self.assertEqual(result["diagnostic"]["code"],expected)
                self.assertEqual(t.trace[0]["diagnostic"],result["diagnostic"])
                self.assertNotIn(PRIVATE,json.dumps([t.trace,result],ensure_ascii=False))
                self.assertFalse(t.granted or t.seeds or t.read or t.results)

    def test_received_response_is_not_a_network_error(self):
        one = tool_call('{"mentions":["登记"]}')
        other = tool_call("{}")
        other.type = "unsupported"
        for reply,code in [(response([]),"missing_tool_call"),
                           (response([one,one]),"multiple_tool_calls"),
                           (response([other]),"invalid_tool_type"),
                           (response([one],"length"),"incomplete_tool_response"),
                           (response([tool_call("[]")]),"invalid_tool_arguments"),
                           (response([tool_call("{" + PRIVATE)]),"JSONDecodeError")]:
            with self.subTest(code=code):
                m = Models({},live=True,cache=False)
                m.client = Mock()
                m.client.chat.completions.create.return_value = reply
                t = self.tools
                t.models = m
                planner = Planner()
                planner.begin(t)
                default = Action(LOOKUP,dict(mentions=["登记"]))
                self.assertIs(planner.choose(t,[LOOKUP],default),default)
                self.assertEqual(planner.errors,[code])
                self.assertEqual(m.stats()["failed"],0)
                self.assertEqual(m.stats()["rejected_stages"],["agent"])
                self.assertFalse(m.stats()["chat_stages"] or planner.rejected)
                self.assertNotIn(PRIVATE,str(m.stats()))
                m.close()

    def test_failure_before_a_response_is_separate_from_format_rejection(self):
        m = Models({},live=True,cache=False)
        m.client = Mock()
        m.client.chat.completions.create.side_effect = [RuntimeError(PRIVATE),response([]),
                                                     response([tool_call('{"mentions":["登记"]}')])]
        for _ in range(2):
            with self.assertRaises(ProviderError):
                m.decide([],[])
        self.assertEqual(m.decide([],[])["name"],LOOKUP)
        data = m.stats()
        self.assertEqual((data["failed"],data["rejected_stages"],data["chat_stages"]),(1,["agent"],["agent"]))
        self.assertNotIn(PRIVATE,str(data))
        m.close()

    def test_rejected_before_dispatch_does_not_count_as_a_tool_call(self):
        for proposal,code in [
            (ask_for(LOOKUP,mentions=[PRIVATE],**{PRIVATE:PRIVATE}),"unexpected_field"),
            (ask_for(LOOKUP,mentions=[{}]),"wrong_type"),
            (dict(name=LOOKUP,arguments=[PRIVATE]),"arguments_not_object"),
            (ask_for(PRIVATE,query=PRIVATE),"tool_not_allowed")]:
            with self.subTest(code=code):
                out,steps = self.answer(proposal)
                self.assertEqual([s["tool"] for s in steps],[SEARCH,LOOKUP,GET])
                step = steps[1]
                self.assertEqual(step["by"],"policy")
                self.assertEqual(step["guard"],"invalid_proposal")
                self.assertEqual(step["guard_detail"]["code"],code)
                self.assertNotIn("replaces",step)
                self.assertEqual(out["decision"]["reason"],"verified_source")

    def test_invalid_mention_is_not_an_empty_lookup_or_a_user_ambiguity(self):
        for empty in [False,True]:
            out,steps = self.answer(ask_for(LOOKUP,mentions=["登记",PRIVATE]),empty=empty)
            self.assertEqual([s["tool"] for s in steps],[SEARCH,LOOKUP,LOOKUP,GET])
            failed,fallback = steps[1:3]
            self.assertEqual((failed["status"],failed["backend"]),("invalid_args","none"))
            self.assertEqual(failed["diagnostic"],dict(code="mention_not_observed",rejected=1,total=2))
            self.assertNotIn("entity_matches",failed)
            self.assertEqual((fallback["by"],fallback["guard"],fallback["replaces"]),("policy","invalid_args",2))
            self.assertEqual(fallback["entity_matches"],dict(ok=0,empty=0,ambiguous=1))
            self.assertEqual(out["decision"]["reason"],"no_direct_evidence" if empty else "verified_source")
            self.assertNotIn("clarification",out)

    def test_dynamic_permissions_are_explained_only_for_the_live_step(self):
        for live,cache in [(True,False),(False,True),(True,True)]:
            with self.subTest(live=live,cache=cache):
                t = self.tools
                t.models = Mock(live=live,cache=cache)
                t.models.decide.return_value = ask_for(FIND,start_clause_version_id=PRIVATE)
                planner = Planner()
                planner.begin(t)
                original = planner.messages[0]["content"]
                fallback = Action(GET,dict(clause_version_ids=["a"]))
                self.assertIs(planner.choose(t,[GET],fallback),fallback)
                self.assertEqual(planner.rejected,dict(tool=FIND,code="tool_not_allowed",available=[GET]))
                system = t.models.decide.call_args.args[0][0]["content"]
                self.assertEqual("本步只允许调用get_clauses" in system,live and not cache)
                self.assertEqual(planner.messages[0]["content"],original)
                self.assertNotIn(PRIVATE,str(planner.rejected))

    def test_only_first_five_shown_ids_are_logged_and_never_reused_as_citations(self):
        base = self.sources.base
        for n in range(6):
            uid = "row"+str(n)
            base.rows[uid] = dict(base.rows["b"],unit_id=uid)
        model = Proposed(ask_for(LOOKUP,mentions=[PRIVATE]),dict(status="empty"))
        out = run_scoped(self.sources,self.q,index=self.index,models=model,reader=lambda *args:[])
        first = out["agent"]["tools"][0]
        self.assertGreater(first["count"],5)
        self.assertEqual(first["candidate_ids"],[h["clause_version_id"] for h in model.observations[0][1]["hits"]])
        self.assertEqual(len(first["candidate_ids"]),5)
        self.assertNotIn("row3",str(out["agent"]["tools"]))
        self.assertEqual(out["citations"],[])
        self.assertFalse(out.get("hits") or out.get("sources"))
        fresh = Toolset(self.sources,self.index,{},None,self.q)
        denied = fresh.invoke(GET,dict(clause_version_ids=first["candidate_ids"]))
        self.assertFalse(denied["clauses"])

    def test_unknown_provider_message_cannot_become_a_guard_or_history(self):
        def failed(_):
            raise ProviderError(PRIVATE)
        out,steps = self.answer(failed)
        self.assertEqual(steps[1]["guard"],"planner_unavailable")
        self.assertEqual(out["agent"]["planner_errors"],["planner_unavailable"])

    def test_only_one_invalid_name_prevents_all_entity_reads(self):
        t = self.tools
        t._matches = Mock(side_effect=AssertionError("must validate the whole request first"))
        t.check_roles = True
        t.reader = Mock(side_effect=AssertionError("no graph reads on rejection"))
        t.hits = [dict(unit_id="a",document_title="演示文件",article_no="第一条",snippet="登记说明")]
        t.invoke(LOOKUP,dict(mentions=["登记","登记说明",PRIVATE]))
        t._matches.assert_not_called()
        t.reader.assert_not_called()
        self.assertEqual(t.trace[0]["diagnostic"]["total"],3)

    def test_no_entity_match_even_when_roles_are_available(self):
        t = self.tools
        t.hits = [dict(unit_id="a",document_title="演示文件",article_no="第一条",snippet="登记说明")]
        t.check_roles = True
        t.reader = lambda *args:[{}]*3
        result = t.invoke(LOOKUP,dict(mentions=["谁办理登记"],entity_types=["Actor"]))
        self.assertEqual(result["status"],"partial")
        step = t.trace[0]
        self.assertEqual((step["count"],step["roles"]),(0,3))
        self.assertEqual(step["entity_matches"],dict(ok=0,empty=1,ambiguous=0))
        self.assertNotIn("diagnostic",step)
        self.assertNotIn("谁办理登记",str(step))

    def test_ungranted_ids_are_not_echoed_in_the_audit_record(self):
        self.tools.invoke(GET,dict(clause_version_ids=[PRIVATE]))
        step = self.tools.trace[0]
        self.assertEqual(step["diagnostic"],dict(code="ungranted_ids",rejected=1))
        self.assertNotIn(PRIVATE,str(step))

    def test_paths_reject_an_ungranted_start_before_accessing_neo4j(self):
        s = dev_sources()
        t = Toolset(s,None,{},None,self.q)
        with self.subTest("unknown start"):
            self.assertEqual(t.invoke(FIND,dict(start_clause_version_id=PRIVATE))["diagnostic"]["code"],
                             "unconfirmed_seed")
        uid = s.unit("start")
        t.seeds.add(uid)
        t.max_hops = 1
        self.assertEqual(t.invoke(FIND,dict(start_clause_version_id=uid,max_hops=2))["diagnostic"]["code"],
                         "depth_out_of_scope")
        self.assertEqual(t.graph_calls,0)
        self.assertNotIn(PRIVATE,str(t.trace))


if __name__=="__main__":
    unittest.main()
