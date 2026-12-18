"""Offline integration tests for the three-stage whole-rule trial and its graph."""
from copy import deepcopy
from collections import Counter
import unittest
from unittest.mock import patch

import caac_whole_archive as ar
import caac_whole_graph as graph
from caac_whole_tasks import sg, ctx


def owners(cards):
    return [[q[2] for q in x["event"]["actors"]] for x in cards]


class WholeRuleReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset=graph.load()
        cls.cases=cls.dataset["cases"]
        cls.report=ctx.read(ar.REPORT)
        cls.g=graph.export(cls.dataset)
        cls.packet=ctx.read(ctx.CONTEXT)["cases"]

    def items(self,sid):
        return self.cases[sid]["cards"]

    def fragment(self,sid):
        return dict(authority="draft_only",issued=0,cases={sid:deepcopy(self.cases[sid])})

    def test_all_reconstructed_without_network(self):
        with patch("socket.socket.connect", side_effect=AssertionError("no connection in offline replay")):
            data,meta=ar.rebuild()
        self.assertTrue(data==self.dataset)
        self.assertTrue(meta==self.report)
        self.assertTrue(meta["cost"]==ctx.read(ar.cost.REPORT))

    def test_packet_identity(self):
        c=self.cases
        self.assertEqual(len(c),44)
        self.assertEqual(len({x["source"]["source_id"] for x in c.values()}),len(c))
        self.assertEqual(Counter(sid[0] for sid in c),{"Q":24,"U":5,"V":9,"W":6})

    def test_source_claim_digest(self):
        self.assertEqual(self.report["sealed_claims"],graph.digest(self.dataset))
        self.assertEqual(ar.gate.block_release(self.dataset),151)
        self.assertTrue(all(ar.verify_case(i,self.cases[i],v) for i,v in self.packet.items()))

    def test_detect_post_review_edit(self):
        c=deepcopy(self.cases["Q09"])
        c["cards"][0]["event"]["actors"].clear()
        with self.assertRaisesRegex(sg.Invalid,"hash mismatch"):
            ar.verify_case("Q09",c,self.packet["Q09"])

    def test_detect_forged_source(self):
        c=deepcopy(self.cases["Q11"])
        c["source"]["span"][2]="异文"
        with self.assertRaisesRegex(sg.Invalid,"packet mismatch"):
            ar.verify_case("Q11",c,self.packet["Q11"])

    def test_moved_reference(self):
        c=deepcopy(self.cases["Q09"])
        c["context"]["X1"]["file_sha256"]="a"*64
        with self.assertRaisesRegex(sg.Invalid,"Cross-version"):
            graph.Graph().add("Q09",c)

    def test_no_borrowed_neighbour(self):
        c=deepcopy(self.cases["Q18"])
        i=next(iter(c["group_evidence"].values()))
        clue=next(k for k in c["links"] if k["kind"]=="neighbour")
        i["ref"].append([clue["trigger"],clue["ref"],c["context"][clue["ref"]]["span"]])
        with self.assertRaisesRegex(sg.Invalid,"borrowed"):
            graph.Graph().add("Q18",c)

    def test_explicit_links(self):
        self.assertEqual([(s,l["trigger"][2]) for s,c in self.cases.items() for l in c["links"]
                          if l["kind"]=="citation" and l["ref"]],
                         [("Q09","本规则第二十二条"),("Q10","本规定第十五条"),("Q19","本办法第二条")])
        self.assertTrue(all(c["context"][l["ref"]]["file_sha256"]==c["source"]["file_sha256"]
                            for c in self.cases.values() for l in c["links"] if l["ref"]))

    def test_never_backfill_next_actor(self):
        self.assertEqual(owners(self.items("Q18")),[[],[],["管制单位"]])

    def test_subject_is_scoped(self):
        self.assertEqual(owners(self.items("Q15")),[["驾驶员"]]*2)
        self.assertEqual(owners(self.items("Q22")),[["通用机场运营人"]]*2+[[]]+[["通用机场运营人"]]*4)

    def test_topic_isnt_a_person(self):
        x,=self.items("Q24")
        self.assertFalse(x["event"]["actors"])
        self.assertEqual(x["subjects"]["topics"][0][2],"系统")
        self.assertEqual(x["triage"]["role"],"object_only")

    def test_provisions_and_places_are_not_agents(self):
        self.assertEqual(owners(self.items("W05")),[[],[]])
        self.assertEqual(owners(self.items("V08")),[[],[],[]])

    def test_delegated_role(self):
        a,b,c=self.items("V01")
        self.assertEqual(owners([a,b,c]),[["民航企事业单位"],["专人"],["专人"]])
        self.assertEqual([b["parent"],c["parent"]],[a["id"]]*2)

    def test_consequence_actor(self):
        self.assertEqual(owners(self.items("Q09")),[["民航地区管理局"]]*3)
        self.assertEqual(self.cases["Q09"]["groups"][0]["original_actor"][0][2],"校验对象的运行管理单位")

    def test_exception_is_local(self):
        x=self.items("Q11")[-1]
        e,=x["exceptions"]
        self.assertEqual((e["target"][2],e["untouched"][2]),("体检合格证持有人","所在单位"))
        self.assertEqual(x["conditional"]["op"],"any")
        self.assertEqual(len(x["conditional"]["members"]),4)
        self.assertTrue(x["triage"]["disagreement"])
        self.assertEqual(x["triage"]["route"],"review_disagreement")

    def test_occurrence_aware_projection(self):
        c=self.cases["W01"]
        self.assertEqual([(x["method"],x["h"][0]) for x in c["recovered"]],
            [("adjacent_condition",299),("adjacent_condition",438),
             ("identical_set_not_order",649),("identical_set_not_order",794)])
        self.assertEqual([x["event"]["focus"][0] for x in c["cards"] if x["event"]["focus"][2]=="担任"],
                         [649,673,794,817])

    def test_examples_remain_examples(self):
        x,=self.items("W03")
        self.assertEqual(x["event"]["focus"][2],"判定")
        m=x["classification"]["members"]
        self.assertEqual(len(m),3)
        ex=[p for i in m for p in i["examples"]]
        self.assertEqual(len(ex),8)
        self.assertEqual([v[2] for p in ex for v in p["operator_may_conflict"]],["高于2% （含）"])

    def test_distinguish_first_and_replayed(self):
        grades=self.report["grades"]
        for stage,first,k,found,n in (("q","development","previous",26,71),
                                       ("v","v_first","typed",7,26),("w","w_first","structured",5,25)):
            self.assertEqual(grades[first][k]["complete"]["tp"],found)
            self.assertEqual(grades[stage+"_replay"]["totals"]["replay"]["complete"]["tp"],n)

    def test_review_does_not_create_acceptances(self):
        for exp,n in (("initial",0),("repeated",1),("contrasts",4)):
            c=self.report["controls_after"][exp]
            self.assertEqual((c["before_missed"],c["after_missed"]),(n,0))
            self.assertLessEqual(c["after_kept"],c["before_kept"])
            self.assertEqual(c["after_caught"],c["before_caught"])
            self.assertGreaterEqual(c["after_inconclusive"]-c["before_inconclusive"],n)

    def test_open_issues_remain_open(self):
        unsigned=[(s,x["event"]["focus"][2]) for s,c in self.cases.items() for x in c["cards"]
                  if x["status"]=="ready_for_independent_read"]
        self.assertEqual(unsigned,[("Q05","制定")])
        self.assertEqual(self.report["publication"],
                         dict(issued=0,human_reviewed=0,version_verified=0,policy="draft_only"))

    def test_no_implied_approval(self):
        for key in ("version_approval","human_approval","status","triage"):
            z=self.fragment("Q05")
            x=z["cases"]["Q05"]["cards"][0]
            if key=="triage":
                x[key]["publish"]=True
            else:
                x[key]="released" if key=="status" else True
            with self.subTest(key=key),self.assertRaises(sg.Invalid):
                graph.export(z)

    def test_forbid_promoted_archives(self):
        z=self.fragment("Q05")
        for c in (dict(z,issued=1),dict(z,authority="approved")):
            with self.assertRaises(sg.Invalid):
                graph.export(c)
        z["cases"]["Q05"]["released"]=True
        with self.assertRaises(sg.Invalid):
            graph.export(z)

    def test_disallow_verdict_swap(self):
        z=self.fragment("Q11")
        z["cases"]["Q11"]["cards"][-1]["triage"]["route"]="awaiting_independent_signoff"
        with self.assertRaisesRegex(sg.Invalid,"Different triage"):
            graph.export(z)

    def test_duplicate_id(self):
        z=self.fragment("Q11")
        z["cases"]["Q11"]["cards"]*=2
        with self.assertRaises(sg.Invalid):
            graph.export(z)

    def test_graph_reproducible(self):
        self.assertTrue(self.g==ctx.read(graph.GRAPH))
        self.assertEqual(self.g["source"],self.report["sealed_claims"])
        self.assertEqual(self.g["authority"],"draft_only")

    def test_graph_receipt(self):
        s=graph.summary(self.g)
        self.assertEqual(ctx.read(graph.PROOF),dict(s,rollback=True,remaining=0))
        self.assertEqual((s["nodes"],s["edges"],s["paths"],s["published"]),(2236,2985,4111,0))

    def test_graph_proofs(self):
        ids={node["key"] for node in self.g["nodes"]}
        for e in self.g["edges"]:
            self.assertIn(e["src"],ids)
            self.assertIn(e["dst"],ids)
            self.assertIn(e["rel"],graph.KINDS)
            self.assertEqual(e["proof"],graph.digest({k:v for k,v in e.items() if k!="proof"}))

    def test_no_unknown_edges(self):
        g=graph.Graph()
        a,b=g.node("a",{}),g.node("b",{})
        for args in [(a,"CITES",a),(a,"CITES","foreign"),(a,"PUBLISH",b)]:
            with self.assertRaises(sg.Invalid):
                g.attach(*args)

    def test_cycles(self):
        g=graph.Graph()
        a,b=g.node("clause",{}),g.node("other",{})
        g.attach(a,"CITES",b)
        g.attach(b,"CITES",a)
        with self.assertRaisesRegex(sg.Invalid,"cycle"):
            graph.expected(dict(edges=g.edges,nodes=list(g.nodes.values())))


if __name__=="__main__":
    unittest.main()
