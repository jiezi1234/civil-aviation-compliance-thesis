"""End-to-end chat, ordinary QA and bounded graph endpoint regressions."""
import os
import unittest
from unittest.mock import patch

from dotenv import dotenv_values
from fastapi.testclient import TestClient

import caac_source_graph as sg
from check_dialogue_api import app, send, start
from check_dialogue_reports import dev_sources
from check_cross_search import EVENT, FACTS, FILING, MATERIALS, SMOKE
from qa_dev.api import make_app
from qa_dev.cross_store import Offline
from qa_dev.corpus import Corpus
from qa_dev.retrieval import Index


class ChatAPI(unittest.TestCase):
    def setUp(self):
        self.h = self.enterContext(TestClient(app()))
        self.auth = start(self.h)
        self.i = 0

    def say(self,msg,**kw):
        response = send(self.h,self.auth,self.i,msg,**kw)
        response.raise_for_status()
        self.i += 1
        data = response.json()
        self.ctx = data["session"]["context"]
        self.last = data["session"]["history"][-1]
        self.assertEqual(self.last["revision"],self.i)
        self.assertFalse(data["reply"]["published"])
        return data["reply"]

    def test_options_and_earlier_evidence(self):
        a = self.say(FILING+"追溯两跳，关注备案材料。")
        self.assertEqual(len(self.ctx["options"]),4)
        b = self.say("第二条路径")
        self.assertEqual(self.ctx["path"]["option"],2)
        self.assertEqual(b["citations"][2]["label"],"第四十八条")
        source = self.h.get("/sessions/turns/1/sources/E3",headers=self.auth).json()
        self.assertEqual(source["focus"],a["citations"][2]["focus"])
        self.assertEqual(source["source"]["label"],"第四十七条")
        self.assertEqual(self.say("E3 原文")["citations"][0]["label"],"第四十八条")
        self.assertEqual(self.say("继续追一跳")["status"],"insufficient_path")
        self.assertEqual(self.ctx["path_keys"],b["path_keys"])
        self.assertEqual(self.say("选择第五条路径")["status"],"option_unavailable")
        self.assertEqual(self.ctx["path_keys"],b["path_keys"])

    def test_bounded_pages_are_complete_and_maintain_global_branch_numbers(self):
        law = "《民用航空导航设备开放与运行管理规定》第六十九条"
        first = self.say(law+"直接引用了哪些条款？")
        self.assertEqual(first["status"],"partial")
        self.assertEqual((first["coverage"]["distinct"],len(first["paths"])),(7,4))
        self.assertEqual(self.ctx["next_offset"],4)
        second = self.say("下一组路径")
        self.assertEqual(second["status"],"source_only")
        self.assertEqual(second["coverage"]["offset"],4)
        self.assertNotIn("next_offset",self.ctx)
        self.assertEqual([c["option"] for c in self.ctx["options"]],[5,6,7])
        self.assertEqual(len({p["steps"][0]["target"] for p in first["paths"]+second["paths"]}),7)
        self.assertTrue(all(len(page["citations"])<=5 for page in (first,second)))
        self.assertEqual(self.say("第六条路径")["path_keys"],[second["paths"][1]["steps"][0]["assertion"]])
        self.assertEqual(self.say("上一组路径")["paths"],first["paths"])
        self.assertEqual(self.say("上一组路径")["status"],"clarify")
        self.say(FILING+"追溯两跳")
        self.assertFalse(self.ctx.get("previous_offsets") or self.ctx.get("next_offset"))

    def test_pages_beyond_ten_never_expand_the_agent_budget(self):
        r = self.say("《公共航空运输旅客服务管理规定》第五十九条引用了哪些条文？")
        answers = []
        while True:
            answers.extend(p["steps"][0]["target"] for p in r["paths"])
            self.assertLessEqual(len(r["citations"]),5)
            self.assertLessEqual(len(self.ctx["options"]),5)
            if not self.ctx.get("next_offset"):
                break
            self.assertEqual(len(answers),self.ctx["next_offset"])
            r = self.say("下一组路径")
        self.assertGreater(len(answers),10)
        self.assertEqual(len(answers),r["search"]["distinct"])
        self.assertEqual(self.say("下一组路径")["status"],"clarify")

    def test_continuation_does_not_change_branches(self):
        self.say(SMOKE+"追一跳")
        self.assertEqual(self.ctx["refs"][1]["label"],"第八条")
        self.assertEqual(self.say("继续追一跳")["status"],"insufficient_path")
        start_path = self.say("第2条路径")["path_keys"]
        two = self.say("继续追一跳")["path_keys"]
        self.assertEqual(two[:1],start_path)
        three = self.say("再走一跳")["path_keys"]
        self.assertEqual(three[:2],two)
        self.assertEqual(self.ctx["prefix"],two)
        self.assertEqual(self.say("再走一跳")["status"],"clarify")
        self.assertEqual(self.ctx["path_keys"],three)
        self.say("改成一跳")
        self.assertEqual(self.ctx["prefix"],[])
        self.assertEqual(self.ctx["refs"][1]["label"],"第八条")

    def test_follow_from_active_reference_and_filter(self):
        self.say(FILING+"追溯一跳")
        one = self.say("从 E2 追溯一跳")
        self.assertEqual(one["citations"][0]["label"],"第八十三条")
        self.assertEqual(self.say("仅看业务关联")["status"],"insufficient_path")
        self.assertFalse(self.ctx["refs"])
        self.assertEqual(self.say("所有关系")["search"]["total"],4)
        self.assertEqual(self.say("从 E5 追溯一跳")["status"],"clarify")
        self.assertEqual(self.say("新话题，从 E2 追溯一跳")["status"],"clarify")
        self.assertEqual(self.ctx,{})

    def test_gate_resume_and_correction(self):
        self.assertEqual(self.say(EVENT+"追溯三跳")["status"],"clarify")
        self.assertEqual(self.say("已确认，符合报告标准，是紧急事件")["missing"],["is_atc"])
        out = self.say("否")
        self.assertEqual(out["citations"][2]["label"],"第十四条")
        self.assertEqual(self.say("更正，非紧急事件")["citations"][2]["label"],"第十五条")
        self.assertEqual(self.say("撤回",facts={"confirmed":None})["missing"],["confirmed"])
        self.assertEqual(self.say("E3原文")["status"],"clarify")
        self.say(FILING+"追溯两跳")
        self.assertEqual(self.ctx["facts"],{})
        self.assertFalse(self.ctx["business"])

    def test_history_proof_ranges(self):
        reply = self.say(EVENT+"追溯两跳",facts=FACTS)
        self.assertEqual(self.last["link_release"],reply["link_release"])
        for step,original in zip(self.last["paths"][0]["steps"],reply["paths"][0]["steps"],strict=True):
            self.assertEqual(step["assertion"],original["assertion"])
            for p,o in zip(step["evidence"],original["evidence"],strict=True):
                c = next(c for c in self.last["citations"] if c["ref"]==p["ref"])
                self.assertTrue(c["start"]<=p["start"]<p["end"]<=c["end"])
                self.assertEqual(c["focus"][p["start"]-c["start"]:p["end"]-c["start"]],o["span"][2])
        self.assertNotIn("sources",self.last)

    def test_stale_metadata_clears_previous_handles(self):
        self.say(FILING+"追溯两跳")
        with patch("qa_dev.cross_reply.verify",side_effect=sg.Invalid("changed")):
            out = self.say("第2条路径")
        self.assertEqual(out["status"],"invalid_evidence")
        self.assertFalse(self.ctx.get("refs"))
        self.assertFalse(self.ctx.get("path_keys"))
        self.assertEqual(self.say("E2")["status"],"clarify")

    def test_report_to_system_has_no_manual_fallback(self):
        with patch("caac_qa_paths.route",side_effect=AssertionError("used labelled answer")), \
             patch("caac_qa_paths.search",side_effect=AssertionError("used labelled path")):
            self.say("境内运输机场已确认航空器受到外来物损伤，事件符合报告标准，且已被判定为紧急事件。"
                     "谁上传签字确认表？事发相关单位先向谁报告，从什么时候起算，多久内提交报告表？")
            self.assertEqual(self.ctx["pending"],["is_atc"])
            out = self.say("不涉及空管")
            self.assertIn("由机场管理机构上传签字的《确认表》",out["answer"])
            self.assertIn("立即通过电话向事发地监管局报告事件信息",out["answer"])
            self.assertIn("事件发生后12小时内",out["answer"])
            chain = self.say("继续追一跳")
            self.assertEqual(chain["path_keys"][:2],out["path_keys"])
            self.assertEqual(chain["citations"][3]["label"],"第十七条")

    def test_offline_graph_never_returns_a_case_answer(self):
        source = dev_sources()
        source.base.pieces = {}
        source.explorer.reader.failure = Offline()
        with TestClient(make_app(source.base,None,{},explorer=source.explorer)) as h:
            r = send(h,start(h),0,"外来物损伤航空器的报告时限？",facts=FACTS).json()["reply"]
            self.assertEqual((r["status"],r["paths"]),("graph_unavailable",[]))
            self.assertNotIn("12小时",r["answer"])
            self.assertEqual(h.post("/paths",json={"start":FILING}).json()["status"],"graph_unavailable")

    def test_ask_and_paths_api(self):
        for data in [dict(start=FILING,hops=0),dict(start=FILING,option=4,max_paths=3),
                     dict(start=FILING,relations=["HAS_VERSION"]),dict(start=FILING,timeout_ms=99999),
                     dict(start=FILING,cypher="MATCH (n) RETURN n")]:
            self.assertEqual(self.h.post("/paths",json=data).status_code,422)
        out = self.h.post("/ask",json={"question":SMOKE+"追溯三跳"}).json()
        self.assertEqual(out["search"]["queries"],3)
        limited = self.h.post("/ask",json={"question":SMOKE+"追溯三跳","hops":2}).json()
        self.assertEqual(limited["status"],"insufficient_path")
        self.assertEqual(self.h.post("/ask",json={"question":SMOKE+"追溯四跳"}).json()["status"],"clarify")
        uid = out["citations"][-1]["unit_id"]
        self.assertEqual(self.h.get("/clauses/"+uid).json()["label"],"第三条")
        data = self.h.post("/paths",json=dict(start=FILING,end=MATERIALS)).json()
        self.assertEqual(data["search"]["total"],1)


@unittest.skipUnless(os.getenv("CAAC_QA_INTEGRATION")=="1","needs staged graph and Chroma")
class LiveNeo4j(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch("caac_qa_paths.evidence",side_effect=AssertionError("offline fixture")))
        cls.enterClassContext(patch("openai.OpenAI",side_effect=AssertionError("unexpected model client")))
        corpus = Corpus()
        index = Index(corpus)
        index.open()
        cls.h = cls.enterClassContext(TestClient(make_app(corpus,index,dotenv_values(sg.ROOT/".env"))))

    def test_direct_graph_and_evidence(self):
        for start,depth,total,final in [(FILING,2,4,"第四十七条"),(SMOKE,3,1,"第三条"),
                                        (EVENT,3,1,"第十七条")]:
            data = dict(start=start,hops=depth,focus="备案材料" if start==FILING else "",
                        facts=FACTS if start==EVENT else {})
            out = self.h.post("/paths",json=data).json()
            self.assertEqual((out["status"],out["search"]["total"]),("source_only",total))
            self.assertEqual(out["search"]["queries"],depth)
            self.assertEqual(out["paths"][0]["source"],"neo4j_cross")
            self.assertEqual(out["citations"][depth]["label"],final)
            for c in out["citations"]:
                original = self.h.get("/clauses/"+c["unit_id"]).json()
                self.assertEqual(original["span"][2][c["start"]:c["end"]],c["focus"])

    def test_query_controls_on_real_edges(self):
        req = dict(start="《民用航空产品和零部件合格审定规定》第21.407条",hops=3,max_paths=2)
        out = self.h.post("/paths",json=req).json()
        self.assertEqual((out["search"]["total"],len(out["alternatives"])),(17,2))
        invalid = self.h.post("/paths",json=req|dict(relations=["REFINES_PROCEDURE"])).json()
        self.assertEqual((invalid["status"],invalid["paths"]),("insufficient_path",[]))
