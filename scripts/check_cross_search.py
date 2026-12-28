"""Run graph traversal and rejection cases against generated local candidates."""
import unittest
from unittest.mock import patch

from pydantic import ValidationError
import caac_source_graph as sg
from qa_dev import cross_route
from qa_dev.cross_reply import query
from qa_dev.cross_search import PathRequest, address
from qa_dev.cross_store import LimitReached, Offline
from check_cross_support import development

FILING = "《公共航空危险品运输地面服务代理人备案管理办法》第十四条"
MATERIALS = "《民用航空危险品运输管理规定》第四十七条"
SMOKE = "《民用机场和民用航空器内禁止吸烟的规定》第十二条"
EVENT = "《运输机场运行安全管理规定》第七十六条"
FACTS = dict(confirmed=True,reportable=True,emergency=True,is_atc=False,domestic=True)


class Traversal(unittest.TestCase):
    def setUp(self):
        self.x = development()

    def find(self,start=FILING,**kw):
        return query(self.x,PathRequest(start=start,**kw))

    def test_strict_limits_and_types(self):
        for values in [dict(hops=0),dict(hops=4),dict(hops=True),dict(exact="true"),
                       dict(max_paths=11),dict(option=3,max_paths=2),dict(timeout_ms=0),
                       dict(timeout_ms=9999),dict(facts={"emergency":1}),dict(facts={"made_up":True}),
                       dict(relations=["STATES"]),dict(relations=[]),dict(prefix=["from client"]),
                       dict(relations=["REFERS_TO","REFERS_TO"])]:
            with self.subTest(values=values),self.assertRaises(ValidationError):
                PathRequest(start=FILING,**values)

    def test_two_hops_not_a_lexical_shortcut(self):
        self.assertEqual(self.find(end=MATERIALS,hops=1)["status"],"insufficient_path")
        r = self.find(focus="备案材料")
        self.assertEqual((r["search"]["queries"],r["search"]["total"]),(2,4))
        self.assertEqual([v["label"] for v in r["citations"]],["第十四条","第八十三条","第四十七条"])
        self.assertEqual([v["rule"] for v in r["paths"][0]["steps"]],["named","internal"])
        self.assertEqual(self.find(end=MATERIALS,hops=3)["status"],"insufficient_path")
        self.assertEqual(self.find(end=MATERIALS,hops=3,exact=False)["path_keys"],r["path_keys"])
        self.assertEqual(self.find(start=MATERIALS,end=FILING,hops=2)["status"],"insufficient_path")
        self.assertEqual(self.find(focus="机场管理机构",relations=["SPECIFIES_DEADLINE"])["paths"],[])

    def test_candidate_ranking_is_only_on_traversed_edges(self):
        a = self.find()
        b = self.find(focus="备案材料")
        self.assertEqual({tuple(v["labels"]) for v in a["alternatives"]},
                         {tuple(v["labels"]) for v in b["alternatives"]})
        sel = self.find(focus="备案材料",option=2,max_paths=2)
        self.assertEqual(len(sel["alternatives"]),2)
        self.assertEqual(sel["search"]["total"],4)
        self.assertEqual(sel["citations"][-1]["label"],"第四十八条")
        self.assertEqual(self.find(option=5)["status"],"option_unavailable")

    def test_three_hops_rechecks_all_earlier_links(self):
        first = self.find(SMOKE,hops=1,option=2)
        self.x.reader.calls.clear()
        r = query(self.x,PathRequest(start=SMOKE,hops=3),prefix=first["path_keys"])
        self.assertEqual(r["path_keys"][:1],first["path_keys"])
        self.assertEqual([v["label"] for v in r["citations"]],["第十二条","第九条","第五条","第三条"])
        self.assertEqual(len(self.x.reader.calls),3)
        self.assertIn("（六）",r["paths"][0]["steps"][1]["qualifier"])
        for step in r["paths"][0]["steps"]:
            self.assertEqual(step["relation"],"REFERS_TO")
            for anchor in step["evidence"]:
                row = r["sources"][anchor["ref"]]
                self.assertEqual(row["unit_id"],anchor["unit_id"])
                sg.span(row["span"][2],*anchor["span"])
        self.assertFalse(r["published"])
        self.assertEqual(query(self.x,PathRequest(start=SMOKE,hops=3),prefix=["missing"])["paths"],[])

    def test_real_cycle_does_not_become_support(self):
        c = self.x.catalog
        first = next(e for e in c.links.values()
                     if any(c.links[k].dst==e.src for k in c.outgoing.get(e.dst,())))
        r = self.find(first.src,hops=2)
        self.assertGreater(r["search"]["cycles"],0)
        for path in r["paths"]:
            units = [path["unit_id"]]+[s["target"] for s in path["steps"]]
            self.assertEqual(len(units),len(set(units)))

    def test_user_supplied_item_scopes(self):
        law = "《民用航空危险品运输管理规定》第八十三条"
        for qualifier,expected in [("第（三）项","第四十七条"),("第4项","第四十八条")]:
            request = cross_route.parse("从"+law+qualifier+"追溯一跳")
            result = query(self.x,request)
            self.assertEqual(result["citations"][-1]["label"],expected)
            self.assertEqual((result["search"]["total"],result["search"]["scope_stops"]),(1,3))
        self.assertEqual(self.find(law+"第五项",hops=1)["status"],"unsupported_scope")
        self.assertEqual(self.find(law+"第一款",hops=1)["status"],"unsupported_scope")
        target = SMOKE.replace("第十二条","第三条")
        self.assertEqual(self.find(SMOKE,end=target+"第三项",hops=3)["status"],"source_only")
        self.assertEqual(self.find(SMOKE,end=target+"第一项",hops=3)["status"],"insufficient_path")
        for suffix in ("之一","第四款","第（一）至（三）项"):
            with self.assertRaises(cross_route.InvalidRequest):
                cross_route.parse(law+suffix+"追溯一跳")

    def test_wrapped_item_label_is_not_a_list_heading(self):
        law = SMOKE.replace("第十二条","第九条")
        self.assertEqual(self.find(law+"第六项",hops=1)["status"],"unsupported_scope")
        self.assertEqual(self.find(law+"第二项",hops=1)["citations"][1]["label"],"第五条")

    def test_condition_gates_and_auxiliary_evidence(self):
        self.assertEqual(set(self.find(EVENT)["missing"]),{"confirmed","reportable"})
        self.assertEqual(self.find(EVENT,facts={"confirmed":False})["status"],"scope_mismatch")
        self.assertEqual(self.find(EVENT,facts=FACTS|{"is_atc":True})["status"],"scope_mismatch")
        short = self.find(EVENT,facts=FACTS)
        self.assertEqual([q["origin"] for q in short["citations"]],["cross"]*3+["support"]*2)
        self.assertEqual([q["label"] for q in short["citations"][-2:]],["第二十七条","第十七条"])
        self.assertEqual(short["paths"][0]["steps"][1]["conditions"],{"emergency":True,"is_atc":False})
        for urgent,label in [(True,"第十四条"),(False,"第十五条")]:
            r = self.find(EVENT,facts=FACTS|{"emergency":urgent},hops=3)
            self.assertEqual([q["label"] for q in r["citations"]][2:4],[label,"第十七条"])
            self.assertEqual(len(r["paths"][0]["steps"]),3)
            self.assertEqual(r["search"]["excluded_by_facts"],1)

    def test_ambiguity_and_nested_title(self):
        self.assertEqual(self.find("第十四条")["status"],"clarify")
        self.assertEqual(self.find("《不存在的文件》第十四条")["status"],"empty")
        self.assertEqual(self.x.reader.calls,[])
        r = self.find(EVENT,facts=FACTS)
        nested = r["alternatives"][0]["labels"][-1]
        self.assertEqual(address(self.x.catalog,nested),[r["citations"][2]["unit_id"]])
        self.assertEqual(self.find(nested,hops=1,facts=FACTS)["citations"][-1]["label"],"第十七条")

    def test_no_truncation_on_budget_or_read_failure(self):
        with patch("qa_dev.cross_search.MAX_STATES",1):
            self.assertEqual(self.find()["status"],"budget_exceeded")
        r = query(self.x,PathRequest(start=EVENT,facts=FACTS),max_evidence=3)
        self.assertEqual((r["status"],r["citations"]),("budget_exceeded",[]))
        for exc,status in [(TimeoutError(),"timeout"),(Offline(),"graph_unavailable"),
                           (LimitReached(),"budget_exceeded"),(sg.Invalid("bad"),"invalid_evidence")]:
            self.x.reader.failure = exc
            r = self.find()
            self.assertEqual((r["status"],r["citations"],r["paths"]),(status,[],[]))

    def test_wall_clock_cutoff(self):
        with patch("qa_dev.cross_search.monotonic",side_effect=[1,2]):
            self.assertEqual(self.find(timeout_ms=100)["status"],"timeout")
        self.assertFalse(self.x.reader.calls)

    def test_text_controls(self):
        self.assertEqual(cross_route.parse(SMOKE+"引用了哪些条款？").hops,1)
        by_end = cross_route.parse("从"+FILING+"到"+MATERIALS+"要几跳？")
        self.assertEqual((by_end.start,by_end.end,by_end.hops,by_end.exact),(FILING,MATERIALS,3,False))
        same = cross_route.parse("从"+SMOKE+"到第三条要几跳？")
        self.assertEqual(len(query(self.x,same)["path_keys"]),3)
        for msg in (SMOKE+"追溯四跳",SMOKE+"查询11跳",SMOKE+"一跳或二跳","从第二条追溯两跳"):
            with self.assertRaises(cross_route.InvalidRequest):
                cross_route.parse(msg)

    def test_direct_citation_stricter_than_related_workflow(self):
        literal = cross_route.parse(EVENT+"引用了哪些文件？")
        self.assertEqual((literal.relations,literal.hops),(["REFERS_TO"],1))
        self.assertEqual(query(self.x,literal.model_copy(update={"facts":FACTS}))["status"],"insufficient_path")
        with self.assertRaises(cross_route.InvalidRequest):
            cross_route.parse("哪些条款引用了"+FILING)
        connected = cross_route.parse(FILING+"与"+MATERIALS+"有什么关系？")
        self.assertEqual((connected.hops,connected.exact),(3,False))
        self.assertEqual(len(query(self.x,connected)["path_keys"]),2)
