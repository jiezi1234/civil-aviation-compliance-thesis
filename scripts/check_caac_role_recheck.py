"""Offline, including counterexamples not used for the G/H regression scoring."""
from copy import deepcopy
from unittest import TestCase,main

import caac_role_recheck as engine
import caac_recheck_eval as evaluation
from check_caac_roles import task

rc,sc=engine.rc,engine.scope


def simulate(t,verbs,picks,*,kind="要求",subject=None,off=0):
    job,rows=task(t,verbs,off)
    for f in rows:
        f["fact"]["kind"]=kind
        if subject:
            f["fact"]["actors"]=[subject]
    inv=rc.inventory(job,rows)
    selected=[]
    for slot,role,text,*uncertain in picks:
        a=t.index(text)+off
        selected.append(dict(slot=slot,role=role,text=text,start=a,end=a+len(text),
                             target="T1",pending=bool(uncertain)))
    first=sc.Scope(job,inv,rows,{"g":dict(axis="actions",logic="all")})
    initial=first.run(selected)
    copy=deepcopy(initial)
    result=engine.Review(job,inv,rows,selected,initial).apply(initial,first.sets)
    assert initial==copy
    return [d for d in result if "recheck" in d]


class Local(TestCase):
    def test_addressee_with_offset(self):
        result=simulate("公司应当向用户说明情况。",["说明"],[(1,"接收","用户")],off=91)
        self.assertEqual(result[0]["start"],96)
        self.assertEqual(result[0]["recheck"]["support"],[95,100])

    def test_paired_verb(self):
        picks=[(i,k,word) for i in (1,2) for k,word in (("执行","经营人"),("接收","旅客"))]
        self.assertEqual(len(simulate("经营人向旅客告知并说明风险。",["告知","说明"],picks)),1)

    def test_unknown_verb_or_wrong_object(self):
        for verb,term in (("开放","旅客"),("说明","资料"),("说明","用户系统"),("说明","办理平台")):
            with self.subTest(verb=verb,term=term):
                self.assertFalse(simulate("向"+term+verb+"。",[verb],[(1,"接收",term)]))

    def test_no_jump_to_another_recipient(self):
        self.assertFalse(simulate("向旅客告知并向机长解释。",["告知","解释"],
                                  [(1,"接收","旅客"),(2,"接收","旅客")]))

    def test_direction(self):
        self.assertFalse(simulate("面向公众说明。",["说明"],[(1,"接收","公众")]))

    def test_model_pending(self):
        self.assertFalse(simulate("向用户说明。",["说明"],[(1,"接收","用户",True)]))

    def test_urgency_is_not_duration(self):
        d,=simulate("公司须及早答复。",["答复"],[(1,"时间","及早")])
        self.assertEqual(d["timing"]["kind"],"timely")
        self.assertNotIn("value",d["timing"])

    def test_modal_is_not_deadline(self):
        self.assertFalse(simulate("公司必须答复。",["答复"],[(1,"时间","必须")]))

    def test_needs_versus_basis(self):
        d,=simulate("根据实际需要安排。",["安排"],[(1,"条件","根据实际需要")])
        self.assertEqual(d["role"],"条件")
        for term in ("根据规定","根据工作方案","根据需要提交的资料"):
            self.assertFalse(simulate(term+"安排。",["安排"],[(1,"条件",term)]))

    def test_subject_relocated_to_local_occurrence(self):
        text="公司负责登记。核实后，公司必须归档。"
        d,=simulate(text,["归档"],[(1,"执行","公司")],off=8)
        self.assertEqual(d["start"],text.rindex("公司")+8)
        self.assertEqual(d["recheck"]["previous"]["start"],8)

    def test_explicit_switch_or_object(self):
        for right in ("公司必须委托机场归档","请公司归档","由另一公司归档","公司应登记，改由机场归档",
                      "公司应登记，公司应归档","公司应登记，机场应归档"):
            with self.subTest(right=right):
                self.assertFalse(simulate("公司负责调查。"+right+"。",["归档"],[(1,"执行","公司")]))


class Scope(TestCase):
    def test_adjacent_explicit_continuation(self):
        picks=[(i,k,w) for i in (1,2) for k,w in (("执行","公司"),("条件","发现问题时"))]
        result=simulate("发现问题时，公司应当登记。同时，公司应当报告。",["登记","报告"],picks)
        self.assertEqual({d["reason"] for d in result},{"local_subject","explicit_continuation"})

    def test_no_transfer_to_different_actor_or_condition(self):
        picks=[(i,k,w) for i in (1,2) for k,w in (("执行","公司"),("条件","发现问题时"))]
        for line in ("同时，部门应当报告","同时，公司应当在停运时，报告","公司应当报告",
                     "同时，公司应当记录。公司应当报告","同时，公司应当另由机场报告"):
            with self.subTest(line=line):
                found=simulate("发现问题时，公司应当登记。"+line+"。",["登记","报告"],picks)
                self.assertNotIn("条件",[d["role"] for d in found])

    def test_heading_with_numbered_duties(self):
        t="企业必须履行以下义务：\n（一）登记；\n（二）保存。"
        d,=simulate(t,["保存"],[(1,"执行","企业")],subject="企业",off=20)
        self.assertEqual(d["reason"],"numbered_duty")
        self.assertFalse(simulate(t,["保存"],[(1,"执行","企业")]))

    def test_no_list_fallback_for_new_operator_or_new_sentence(self):
        for clause in ("（二）由公司保存","（二）部门应当保存","（二）机场管理机构保存",
                       "（二）开展保存","（二）留存。保存","另行保存"):
            t="企业必须履行以下义务：\n（一）登记；\n"+clause+"。"
            with self.subTest(clause=clause):
                self.assertFalse(simulate(t,["保存"],[(1,"执行","企业")],subject="企业"))

    def test_enforcement_branch(self):
        t="由监管部门责令整改；拒不整改的，没收所得。"
        d,=simulate(t,["责令","没收"],[(i,"执行","监管部门") for i in (1,2)],kind="后果")
        self.assertEqual(d["reason"],"sanction_continuation")

    def test_target_stays_in_severity_branch(self):
        t="经营人违反规定的，给予警告；情节特别严重的，吊销许可。"
        d,=simulate(t,["警告","吊销"],[(i,"被处理","经营人") for i in (1,2)],kind="后果")
        self.assertEqual(d["reason"],"sanction_continuation")

    def test_do_not_share_materials_or_infer_actor(self):
        t="由机关检查档案；逾期未整改的，没收所得。"
        self.assertFalse(simulate(t,["检查","没收"],[(2,"执行","机关"),(1,"材料","档案"),
                                                    (2,"材料","档案")],kind="后果"))

    def test_no_enforcement_jump(self):
        for branch in ("未登记的，","情节严重的，改由市局","逾期未改正的，责令改正；其他情况，",
                       "情节严重的，由市局责令；拒不改正的，","情节严重的，市局责令；拒不改正的，"):
            with self.subTest(branch=branch):
                self.assertFalse(simulate("由机关警告；"+branch+"没收。",["警告","没收"],
                                          [(i,"执行","机关") for i in (1,2)],kind="后果"))


class Regression(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=evaluation.read(evaluation.OUT/"回归统计.json")
        cls.events=evaluation.read(evaluation.OUT/"逐项变动.json")

    def test_exact_delta_and_no_regression(self):
        for name,gain in (("H",0),("G",21)):
            s=self.data[name]
            self.assertEqual(s["changes"],dict(gained=gain,lost=0,introduced=0,removed=0))
            self.assertEqual(s["before"]["action"],s["after"]["action"])
            self.assertEqual(len(self.events[name]),gain)
        self.assertEqual(self.data["G"]["restored"],self.data["G"]["previous_losses"])
        self.assertEqual(self.data["G"]["restored"],17)

    def test_graph_gate(self):
        self.assertEqual(self.data["G"]["supported_changes"],dict(gained=8,lost=0,introduced=0,removed=0))
        for name in self.data:
            out=evaluation.read(evaluation.OUT/(name+"-候选子图.json"))
            ids={n["node_id"] for n in out["graph"]["nodes"]}
            ev={e["evidence_id"] for e in out["graph"]["evidence"]}
            self.assertTrue(all(e["from_node_id"] in ids and e["to_node_id"] in ids
                                and set(e["evidence_ids"])<=ev for e in out["graph"]["edges"]))
            self.assertTrue(all(d["status"]=="applies" and d["action_id"] in out["action_nodes"]
                                and d["evidence_id"] in ev for d in out["roles"]))
            for d in out["roles"]:
                if "recheck" in d:
                    self.assertIn(d["recheck"]["evidence_id"],ev)

    def test_original_hold_is_kept(self):
        old=evaluation.read(evaluation.v.OUT/"角色证据.json")
        new=evaluation.read(evaluation.OUT/"G-角色证据.json")
        for f,g in zip(old["facts"],new["facts"],strict=True):
            self.assertEqual(f["fact_id"],g["fact_id"])
            if f["status"]=="hold":
                self.assertEqual(g["status"],"hold")
            if f["sample_id"]=="G06" and f["fact"]["focus"]=="处以":
                self.assertIn("recheck_action_pending",g["remaining"])
                self.assertIn("partial_role_group",g["previous_hold_reasons"])

    def test_provenance_and_frozen_inputs(self):
        labels=evaluation.read(evaluation.v.LABELS)
        bundle=evaluation.read(evaluation.OUT/"G-角色证据.json")
        raw=evaluation.read(evaluation.v.PANEL)
        text={s["sample_id"]:s["job"]["targets"][0]["text"] for s in raw["samples"]}
        for d in bundle["role_decisions"]:
            if "recheck" not in d:
                continue
            audit=d["recheck"]
            seg=text[d["sample_id"]]
            self.assertEqual(seg[d["start"]:d["end"]],d["text"])
            self.assertEqual(bundle["spans"][audit["previous"]["evidence_id"]]["quote"],d["text"])
            self.assertEqual(bundle["spans"][audit["evidence_id"]]["quote"],seg[slice(*audit["support"])])
        for supported,k in ((True,"supported_after"),(False,"after")):
            score=evaluation.scoring.evaluate(labels,bundle,supported)
            self.assertEqual(evaluation.scoring.summary(score),self.data["G"][k])

    def test_original_checks(self):
        frozen=evaluation.read(evaluation.v.OUT/"独立评估统计.json")
        self.assertEqual(self.data["G"]["probes"],frozen["probes"])


if __name__=="__main__":
    main()
