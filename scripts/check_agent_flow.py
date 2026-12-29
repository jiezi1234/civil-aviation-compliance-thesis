"""Use a scripted tool-calling model to vary plans without any online inference."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import caac_qa_paths as fixture
from check_dialogue_reports import dev_sources
from qa_dev.agent import TurnAgent, EVENT, SEARCH, LOOKUP, FIND, GET, run
from qa_dev.agent_tools import Toolset
from qa_dev.cross_store import Offline
from qa_dev.demo import AGENT_CASE, QUESTIONS
from qa_dev.flow import Question, run_scoped
from qa_dev.provider import ProviderError


def ask_for(name,**params):
    return {"name":name,"arguments":params}


class Model:
    def __init__(self,*proposals):
        self.proposals = iter(proposals)
        self.observations = []

    def embed(self,texts):
        return [[.5]]

    def chat(self,stage,*args):
        if stage=="parse":
            return dict(intent="lookup",terms=[])
        return dict(status="found",citations=["E1.1"])

    def decide(self,messages,tools):
        names = [t["function"]["name"] for t in tools]
        self.observations.append((names,json.loads(messages[-1]["content"])))
        value = next(self.proposals,None)
        if value is None:
            raise ProviderError("cache_miss")
        if callable(value):
            return value(self.observations[-1][1])
        return value


def observed_path(data):
    return ask_for(GET,clause_version_ids=data["paths"][0]["clause_version_ids"])


def names(out):
    return [e["tool"] for e in out["agent"]["tools"]]


class Planning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = dev_sources()
        cls.uid = cls.s.unit("start")
        cls.form = cls.s.unit("form")
        cls.index = SimpleNamespace(search=lambda vector: [
            dict(unit_id=cls.uid,score=1),dict(unit_id=cls.form,score=0.8)])

    def setUp(self):
        reader = self.s.explorer.reader
        reader.calls.clear()
        reader.failure = None

    def graph(self,hops,**extra):
        return ask_for(FIND,start_clause_version_id=self.uid,max_hops=hops,**extra)

    def query(self,model,q=AGENT_CASE,**opts):
        return run_scoped(self.s,Question(question=q,**opts),models=model,index=self.index,
                          reader=lambda *args:[])

    def test_same_recall_can_use_text_or_graph(self):
        query = "确认表由谁上传？"
        text = Model(ask_for(GET,clause_version_ids=[self.form]))
        out = self.query(text,query,facts=fixture.FIX)
        self.assertEqual(names(out),[SEARCH,GET])
        self.assertEqual(out["citations"][0]["unit_id"],self.form)
        self.assertFalse(self.s.explorer.reader.calls)
        enhanced = Model(self.graph(1),observed_path)
        other = self.query(enhanced,query,facts=fixture.FIX)
        self.assertEqual(text.observations[0],enhanced.observations[0])
        self.assertEqual(set(enhanced.observations[0][0]),{LOOKUP,FIND,GET})
        self.assertEqual(names(other),[SEARCH,FIND,GET])
        self.assertEqual(other["paths"][0]["steps"][0]["rule"],"event_form")
        self.assertEqual(len(self.s.explorer.reader.calls),1)

    def test_natural_question_can_cite_a_sentence_after_graph_lookup(self):
        m = Model(self.graph(1),observed_path)
        m.chat = Mock(side_effect=[dict(intent="lookup",terms=[]),
                                   dict(status="found",citations=["E2.1"],answer="不能采信的文字")])
        out = self.query(m,"确认表由谁上传？",facts=fixture.FIX)
        self.assertEqual(out["status"],"source_only")
        self.assertIn("[E2]",out["answer"])
        self.assertIn("机场管理机构",out["answer"])
        self.assertNotIn("不能采信的文字",out["answer"])
        self.assertEqual(len(out["paths"][0]["steps"]),1)
        self.assertEqual(m.chat.call_args.args[0],"select")

    def test_graph_connection_does_not_prove_the_answer(self):
        for selection,expected in [(dict(status="empty",citations=[]),"empty"),
                                   (dict(status="clarify",citations=[]),"empty"),
                                   (ProviderError("cache_miss"),"unavailable"),
                                   (dict(status="found",citations=["E99.1"]),"invalid_evidence")]:
            m = Model(self.graph(1),observed_path)
            m.chat = Mock(side_effect=[dict(intent="lookup",terms=[]),selection])
            out = self.query(m,"确认表由谁上传？",facts=fixture.FIX)
            self.assertEqual(out["status"],expected)
            self.assertNotIn("由机场管理机构上传",out["answer"])
            self.assertEqual(bool(out["paths"]),expected!="invalid_evidence")
            self.assertEqual(out["decision"]["action"],"insufficient_evidence" if expected=="empty" else "error")
            self.assertNotIn("clarification",out)
            if expected=="empty":
                self.assertIn("仅展示条文之间的关联",out["answer"])
            if expected=="unavailable":
                self.assertEqual(out["degraded"],"selection_unavailable")

    def test_two_step_plan_and_proofs(self):
        agent = Model(ask_for(LOOKUP,mentions=[EVENT]),self.graph(1),self.graph(2),observed_path)
        out = self.query(agent)
        self.assertEqual(names(out),[SEARCH,LOOKUP,FIND,FIND,GET])
        self.assertEqual(out["agent"]["mode"],"model")
        self.assertFalse(out["agent"]["planner_errors"])
        self.assertEqual(out["agent"]["graph_hops"],2)
        self.assertEqual(agent.observations[2][1]["paths"][0]["relations"],["REFINES_PROCEDURE"])
        self.assertIn("SPECIFIES_DEADLINE",agent.observations[3][1]["paths"][0]["relations"])
        self.assertEqual(out["agent"]["tools"][-1]["proofs"],8)
        self.assertEqual([c["label"] for c in out["citations"]],
                         ["第七十六条","第二十八条","第十四条","第二十七条","第十七条"])
        self.assertEqual(len({e for p in out["paths"][0]["steps"] for e in p["evidence_ids"]}),8)
        self.assertIn("12小时",out["answer"])

    def test_initial_two_hops_skip_unnecessary_tools(self):
        m = Model(self.graph(2),observed_path)
        out = self.query(m)
        self.assertEqual(names(out),[SEARCH,FIND,GET])
        self.assertEqual(out["agent"]["graph_hops"],2)
        self.assertEqual(out["agent"]["tools"][1]["by"],"model")

    def test_wrong_origin_rejected_before_query(self):
        model = Model(ask_for(FIND,start_clause_version_id=self.form),self.graph(2),observed_path)
        out = self.query(model)
        self.assertEqual(names(out),[SEARCH,LOOKUP,FIND,GET])
        self.assertEqual(out["agent"]["tools"][1]["guard"],"wrong_seed")
        self.assertEqual(out["agent"]["tools"][1]["by"],"policy")
        self.assertEqual(self.s.explorer.reader.calls[0][0],{self.uid})

    def test_retry_after_narrow_relation_query(self):
        model = Model(self.graph(2,relation_types=["REFINES_PROCEDURE"]),self.graph(2),observed_path)
        out = self.query(model)
        self.assertEqual(names(out),[SEARCH,FIND,FIND,GET])
        self.assertEqual(model.observations[1][1]["status"],"empty")
        self.assertEqual(out["agent"]["graph_hops"],2)
        self.assertIn("12小时",out["answer"])

    def test_no_loop_when_model_repeats_query(self):
        out = self.query(Model(self.graph(1),self.graph(1)))
        self.assertIn("invalid_args",out["agent"]["planner_errors"])
        self.assertEqual(out["status"],"source_only")
        self.assertEqual(len(self.s.explorer.reader.calls),3)
        self.assertEqual(names(out),[SEARCH,FIND,FIND,FIND,GET])

    def test_forged_and_malformed_arguments_never_read(self):
        for action in (ask_for("write",text="hidden"),ask_for(FIND,start_clause_version_id=self.uid,facts={}),
                       ask_for(GET,clause_version_ids=[{}]),ask_for(GET,clause_version_ids=[self.uid]),
                       ask_for(GET,clause_version_ids=[self.uid],evidence_ids=["fake"])):
            with self.subTest(action=action):
                out = self.query(Model(self.graph(2),action))
                self.assertEqual(out["status"],"source_only")
                self.assertTrue(out["agent"]["planner_errors"])
                self.assertEqual(out["agent"]["tools"][-1]["by"],"policy")
                self.assertNotIn("fake",str(out))
                self.assertEqual(len(out["citations"]),5)

    def test_unavailable_planner_reverts_to_rules(self):
        out = self.query(Model())
        self.assertEqual(names(out),[SEARCH,LOOKUP,FIND,FIND,GET])
        self.assertEqual(out["agent"]["mode"],"policy")
        self.assertEqual(out["agent"]["planner_errors"],["cache_miss"])

    def test_missing_facts_expose_no_time(self):
        m = Model(self.graph(2))
        out = self.query(m,"外来物疑似损伤航空器，报告时限是什么？")
        self.assertEqual(out["status"],"clarify")
        self.assertNotIn("12小时",str(out))
        self.assertFalse(out["hits"])
        self.assertFalse(m.observations)
        self.assertNotIn(FIND,names(out))

    def test_explicit_path_and_conflict(self):
        m = Model()
        out = self.query(m,QUESTIONS["path"]["question"],facts=fixture.FIX)
        self.assertEqual(names(out),[SEARCH,LOOKUP,FIND,GET])
        self.assertFalse(m.observations)
        out = self.query(m,facts={"domestic":False})
        self.assertEqual(out["status"],"clarify")
        self.assertFalse(names(out))

    def test_exact_address_beyond_vector_index(self):
        address = "《公共航空危险品运输地面服务代理人备案管理办法》第十四条"
        out = self.query(Model(),address+"原文")
        self.assertEqual(names(out),[SEARCH,LOOKUP,GET])
        self.assertEqual(out["status"],"source_only")
        self.assertEqual(out["citations"][0]["label"],"第十四条")
        self.assertNotIn(out["citations"][0]["unit_id"],self.s.base.rows)
        self.assertFalse(out["hits"])
        for suffix in ("第一款","第（一）项","至第十六条"):
            self.assertEqual(self.query(Model(),address+suffix)["status"],"unsupported_scope")
        bad = self.query(Model(),"《不存在的文件》第十四条原文")
        self.assertEqual(bad["status"],"empty")
        self.assertFalse(bad["hits"] or bad["citations"])
        self.assertFalse(self.s.explorer.reader.calls)

    def test_no_graph_fabrication_on_failure(self):
        reader = self.s.explorer.reader
        for failure,status in [(Offline(),"graph_unavailable"),(TimeoutError(),"timeout")]:
            with self.subTest(status=status):
                reader.failure = failure
                out = self.query(Model(self.graph(2)))
                self.assertEqual(out["status"],status)
                self.assertFalse(out["citations"] or out["paths"] or out["hits"])
        reader.failure = Offline()
        out = self.query(Model(self.graph(1)),"确认表由谁上传？",facts=fixture.FIX)
        self.assertEqual(out["status"],"source_only")
        self.assertEqual(out["degraded"],"graph_unavailable")
        self.assertFalse(out["paths"])

    def test_partial_question_can_get_just_the_procedure(self):
        query = AGENT_CASE.replace("空管单位不是事发相关单位。","")
        out = self.query(Model(self.graph(1),observed_path),query)
        self.assertEqual(out["status"],"clarify")
        self.assertEqual(out["missing"],["is_atc"])
        self.assertIn("由机场管理机构上传",out["answer"])
        self.assertNotIn("12小时",str(out))
        self.assertNotIn("第十四条",str(out))
        self.assertEqual(out["agent"]["graph_hops"],1)
        self.assertEqual(self.s.explorer.reader.calls, [({self.uid},["REFINES_PROCEDURE"])])
        self.s.explorer.reader.failure = Offline()
        fallback = self.query(Model(self.graph(1)),query)
        self.assertEqual(fallback["status"],"clarify")
        self.assertEqual(fallback["degraded"],"graph_unavailable")
        self.assertFalse(fallback["paths"])
        self.assertNotIn("上传",fallback["answer"])

    def test_call_limit_and_evidence_limit(self):
        t = Toolset(self.s,self.index,{},Model(self.graph(2)),Question(question=AGENT_CASE,facts=fixture.FIX),
                    call_limit=2)
        out = run(TurnAgent(t,kind="report"))
        self.assertEqual(out["status"],"budget_exceeded")
        self.assertFalse(out["citations"])
        self.assertEqual(len(names(out)),2)
        out = self.query(Model(self.graph(2)),top_k=3)
        self.assertEqual(out["status"],"budget_exceeded")
        self.assertFalse(out["paths"])

    def test_vector_baseline_no_planner(self):
        m = Model(self.graph(1))
        out = self.query(m,"确认表由谁上传？",mode="vector")
        self.assertEqual(names(out),[SEARCH,GET])
        self.assertFalse(m.observations or self.s.explorer.reader.calls)


if __name__=="__main__":
    unittest.main()
