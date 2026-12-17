"""Event boundary, amount, branch, provenance and regression checks (no inference)."""
from copy import deepcopy
from unittest import TestCase,main

import caac_event_boundaries as rule
import caac_event_links as engine
import caac_event_eval as evaluate


def seg(t,offset=0):
    return dict(text=t,start=offset,end=offset+len(t),unit_id="unit",doc_version_id="doc",body_sha256="body")


def fact(s,word,kind="要求",*,nth=0,located=True):
    off=s["start"]
    a=rule.actions.occurrences(s["text"],word)[nth]
    span=rule.sc.evidence(s,a,a+len(word))
    item=dict(fact_id=str(a),target="T1",fact=dict(kind=kind,focus=word,quote=s["text"],recipients=[],
              source_span=dict(start=off,end=s["end"],unit_id="unit",body_sha256="body")))
    if located:
        item["action"]=dict(focus=span,branch=None,action_id="a"+str(a))
    return item


def proposal(t,word,kind="要求",**kw):
    s=seg(t,17)
    return rule.propose(s,fact(s,word,kind,**kw))


def extra(t,word,kind="要求"):
    s=seg(t,30)
    f=fact(s,word,kind)
    return list(rule.extra(s,f,rule.propose(s,f)))


def fine(t,head="罚款",nth=0):
    s=seg(t,113)
    return rule.fine(s,fact(s,head,nth=nth)["action"]["focus"])


class Boundaries(TestCase):
    def test_compound_both_fragments(self):
        for word in ("组织","修订"):
            pos=proposal("应当组织修订安全手册。",word)
            self.assertEqual((pos["word"],pos["a"],pos["b"]),("组织修订",2,6))

    def test_object_and_different_clauses(self):
        for t in ("机场应当组织人员修改手册。","组织，修改手册。","组织修改意见。","组织修改手册的，予以警告。"):
            with self.subTest(t=t):
                self.assertIsNone(proposal(t,"组织")["reason"])

    def test_list_trigger(self):
        t="有下列情形之一的，予以警告：\n（一）组织修改手册的；\n（二）提交虚假材料的。"
        self.assertIsNone(proposal(t,"组织")["reason"])

    def test_light_verb(self):
        self.assertEqual(proposal("定期开展核查。","核查")["word"],"开展")
        self.assertEqual(proposal("企业须核查资料。","核查")["word"],"核查")

    def test_only_explicit_followup_duty(self):
        self.assertEqual([v["word"] for v in extra("定期开展核查，并确保记录完整。","开展")],["确保"])
        for text in ("开展培训，以确保达标。","开展检查时，确保安全。","开展培训后，确保达标。"):
            self.assertFalse(extra(text,"开展"))

    def test_permission_and_negative(self):
        self.assertEqual(proposal("可以设立分支机构。","设立","范围",located=False)["kind"],"要求")
        for t in ("不可以设立分支机构。","可以设立的范围。","设立范围由部门确定。"):
            self.assertIsNone(proposal(t,"设立","范围",located=False))

    def test_repeated_occurrence_only_with_one_modal(self):
        text="在该区运行的设备必须按照运行规则运行。"
        self.assertEqual(proposal(text,"运行",located=False)["a"],text.rindex("运行"))
        self.assertIsNone(proposal("必须运行，必须运行。","运行",located=False))

    def test_prohibition_not_consequence(self):
        self.assertEqual(proposal("禁止登机。","登机","后果")["kind"],"要求")
        self.assertEqual(proposal("不得入内的，予以处理。","入内","后果")["kind"],"后果")

    def test_interval_and_unit(self):
        d,=extra("每周开展一次，最大间隔不得超过十天。","开展")
        self.assertEqual(d["term"]["text"],"十天")
        self.assertEqual(d["reason"],"independent_limit")
        self.assertFalse(extra("每周开展一次，下一次另行决定。","开展"))

    def test_reject_foreign_or_changed_proof(self):
        s=seg("必须组织修订手册。")
        f=fact(s,"组织")
        for key in ("body_sha256","unit_id"):
            wrong=deepcopy(f)
            wrong["fact"]["source_span"][key]="other"
            with self.assertRaises(ValueError):
                rule.propose(s,wrong)
        f["action"]["focus"]["start"]+=1
        with self.assertRaises(ValueError):
            rule.propose(s,f)


class Sanctions(TestCase):
    def test_fine_head_and_offset(self):
        t="情节严重的，处以二万元以上五万元以下罚款。"
        m=fine(t)
        self.assertEqual((m["head"]["text"],m["head"]["start"]),("处以",113+t.index("处以")))
        self.assertEqual((m["lower"],m["upper"],m["unit"]),("20000","50000","元"))
        self.assertEqual(proposal(t,"罚款","后果")["word"],"处以")

    def test_stay_inside_the_branch(self):
        t="处1万元以下罚款；情节严重的，处3万元以上5万元以下罚款。"
        self.assertEqual((fine(t)["lower"],fine(t)["upper"]),(None,"10000"))
        self.assertEqual(fine(t,nth=1)["lower"],"30000")

    def test_multiplier(self):
        m=fine("并处违法所得一倍以上三倍以下的罚款。")
        self.assertEqual((m["unit"],m["basis"]["text"],m["lower"],m["upper"]),("倍","违法所得","1","3"))
        self.assertEqual(fine("处违法所得10％以上20％以下罚款")["unit"],"%")
        self.assertEqual(fine("处二倍罚款")["status"],"review")

    def test_chinese_places(self):
        self.assertEqual(fine("处十万零五千元罚款")["lower"],"105000")
        self.assertEqual(fine("处人民币三百万元罚款")["upper"],"3000000")
        self.assertEqual(fine("处一万五元罚款")["status"],"review")

    def test_decimals_no_binary_float(self):
        self.assertEqual(fine("处人民币１．０００１万元罚款")["upper"],"10001.0000")
        self.assertEqual(fine("处500元以上2万元以下的罚款")["lower"],"500")

    def test_bounds(self):
        self.assertEqual(fine("处2万元以上罚款")["upper"],None)
        self.assertEqual(fine("处不超过5000元的罚款")["lower"],None)
        for text in ("处2万元以上1万元以下罚款","处3万元以上5倍以下罚款","处不低于3万元以下罚款"):
            self.assertEqual(fine(text)["status"],"review")

    def test_negative_or_nominal_money(self):
        for t in ("不予处以3万元罚款","免予处1万元罚款","不得并处200元罚款"):
            self.assertEqual(fine(t)["status"],"review")
        for t in ("已缴纳2万元罚款","罚款收据","免予罚款","处违法所得罚款"):
            self.assertIsNone(fine(t))

    def test_embedded_or_parallel(self):
        for t,outer,inner,expected in (
                ("责令立即停止运行。","责令","停止",True),("责令改正，停止其飞行。","责令","停止",False),
                ("开展自查。","开展","自查",True),("组织编制手册。","组织","编制",True),
                ("并处3万元罚款。","并处","罚款",True),("处2万元罚款，并处5万元罚款。","处","并处",False)):
            s=seg(t,20)
            pair=[dict(fact(s,w,"后果"),status="direct") for w in (outer,inner)]
            self.assertEqual(bool(engine.fragments({"T1":s},pair)),expected,t)

    def test_parallel_sanctions_skip_inner_command(self):
        t="责令停止销售，没收违法所得，并处违法所得一倍以上二倍以下罚款。"
        self.assertEqual([x["word"] for x in extra(t,"责令","后果")],["没收","并处"])
        self.assertFalse(extra("责令停止制造、销售。","责令","后果"))
        self.assertFalse(extra("责令停止；情节严重的，处以二万元罚款。","责令","后果"))

    def test_command_ambiguity(self):
        t="责令整改或者停止其运营。"
        s=seg(t,41)
        f=fact(s,"责令","后果")
        detail=rule.sc.describe(s,rule.propose(s,f))
        event=rule.classify(s,detail)
        self.assertEqual(event["ambiguous"]["alternative"]["text"],"停止")
        self.assertEqual(event["content"]["text"],"整改或者停止其运营")

    def test_actor_switch_blocks_sanction_context(self):
        for suffix in ("情节严重的，另由市局没收所得","当事人变更的，没收所得","情节严重的，乙公司没收所得"):
            t="甲公司违反规定的，由监管部门责令改正；"+suffix
            s=seg(t)
            fs=[fact(s,w,"后果") for w in ("责令","没收")]
            agency=rule.sc.evidence(s,t.index("监管部门"),t.index("监管部门")+4)
            local={fs[0]["fact_id"]:[dict(agency,status="applies",role="执行",slot=1)],fs[1]["fact_id"]:[]}
            engine.sanction_context(s,fs,local)
            self.assertIn("violation",fs[0])
            self.assertNotIn("violation",fs[1])


class Panels(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=evaluate.prev.read(evaluate.OUT/"回归统计.json")
        cls.bundle=evaluate.prev.read(evaluate.OUT/"G-事件证据.json")
        cls.graph=evaluate.prev.read(evaluate.OUT/"G-候选子图.json")

    def test_both_panels(self):
        for name,n in (("H",82),("G",68)):
            m=self.data[name]
            self.assertEqual(m["samples"],24)
            admitted=m["admitted_after"]["action"]
            self.assertEqual(admitted["tp"]+admitted["fp"],m["actions_in_preview"])
            self.assertEqual(m["relations"]["lost"],0)
            for group in ("before","after","supported_before","supported_after"):
                self.assertEqual(m[group]["action"]["tp"]+m[group]["action"]["fn"],n)
            for k,sha in m["hashes"].items():
                self.assertEqual(sha,evaluate.v.p.sha((evaluate.v.p.ROOT/k).read_bytes()))
        self.assertEqual(self.data["H"]["before"],self.data["H"]["after"])
        self.assertEqual(self.data["G"]["after"]["action"]["tp"],67)
        self.assertEqual(self.data["G"]["after"]["relation"]["tp"],124)

    def test_five_dispositions(self):
        xs=[x for x in self.graph["consequences"] if x["sample_id"]=="G10"]
        self.assertEqual([x["category"] for x in xs],["责令","责令","罚款","罚款","没收"])
        self.assertEqual(len({x["action_id"] for x in xs}),5)
        self.assertEqual([x["content"]["text"] for x in xs[:2]],["限期改正","停止制造、销售"])
        for x in xs:
            self.assertEqual([a["text"] for a in x["party"]],["制造商"])
            self.assertEqual([a["text"] for a in x["agency"]],["民航行政机关"])
            self.assertIn(x["violation"],x["conditions"])
        self.assertEqual([d["text"] for d in xs[0]["violation_materials"]],["相关技术资料","文件"])
        self.assertEqual([x["fine"]["upper"] for x in xs[2:4]],["100000","200000"])
        self.assertEqual(xs[-1]["object"]["text"],"违法所得")
        self.assertEqual([x["branch_conditions"][0]["text"] for x in xs[2:4]],
                         ["尚未造成危害后果的","已造成危害后果的"])
        self.assertNotEqual(xs[2]["conditions"][0],xs[3]["conditions"][0])

    def test_graph_integrity(self):
        for k in ("H","G"):
            data,preview=(evaluate.prev.read(evaluate.OUT/(k+"-"+n+".json")) for n in ("事件证据","候选子图"))
            evaluate.verify(data,preview)
            for group in data["role_groups"]:
                self.assertTrue(any(d["action_id"]==group["action_id"] for d in data["role_decisions"]))
            for d in data["role_decisions"]:
                if "from_action" in d:
                    self.assertIn(d["from_action"],{f["action"]["action_id"] for f in data["facts"] if f.get("action")})

    def test_ambiguity_is_held(self):
        g09,=[d for d in self.bundle["consequences"] if d["sample_id"]=="G09"]
        self.assertEqual(g09["status"],"hold")
        self.assertEqual(len(g09["ambiguous"]["readings"]),2)
        self.assertNotIn(g09["action_id"],self.graph["action_nodes"])

    def test_interval_separate_from_frequency(self):
        facts=[f for f in self.bundle["facts"] if f["sample_id"]=="G14"]
        limit,=[f for f in facts if f["fact"]["focus"]=="超过"]
        self.assertEqual(limit["action"]["threshold"]["operator"],"lte")
        self.assertEqual(limit["action"]["threshold"]["value"],4)
        self.assertEqual(limit["fact"]["times"],["四个月"])
        self.assertNotIn("最大间隔不得超过四个月",facts[0]["fact"]["times"])

    def test_group_kept_after_compound_change(self):
        f,=[f for f in self.bundle["facts"] if f["sample_id"]=="G15"]
        self.assertEqual(f["fact"]["focus"],"组织修改")
        self.assertEqual(f["fact"]["materials"],["手册"])
        self.assertNotIn("手册",f["fact"]["conditions"])
        gid,=f["action"]["group_ids"]
        group=self.bundle["groups"][gid]
        self.assertEqual((group["logic"],len(group["alternatives"])),("any",5))
        self.assertIn("partial_condition_group",f["remaining"])
        self.assertNotIn(f["action"]["action_id"],self.graph["action_nodes"])

    def test_provisional_actions_do_not_bypass_review(self):
        for f in self.bundle["facts"]:
            if "parent_fact_id" in f or "new_action_role_review" in f["remaining"]:
                self.assertEqual(f["status"],"hold")
                self.assertNotIn(f["action"]["action_id"],self.graph["action_nodes"])

    def test_replay_is_pure_and_target_bound(self):
        prior=evaluate.read("G-角色证据")
        plan=[(s["job"],s["sample_id"]) for s in evaluate.prev.read(evaluate.v.PANEL)["samples"]]
        old=deepcopy(prior)
        result=engine.normalize(plan,prior)
        self.assertEqual(prior,old)
        self.assertEqual(result["event_changes"],self.bundle["event_changes"])
        with self.assertRaises(ValueError):
            engine.normalize(plan,result)
        plan[0][0]["targets"][0]["text"]="篡改"
        with self.assertRaises((ValueError,AssertionError)):
            engine.normalize(plan,prior)


    def test_extra_inner_order_verb_is_archived_instead_of_counted_twice(self):
        prior=evaluate.read("G-角色证据")
        plan=[(s["job"],s["sample_id"]) for s in evaluate.prev.read(evaluate.v.PANEL)["samples"]]
        parent=next(f for f in prior["facts"] if f["sample_id"]=="G10" and "停止制造" in f["fact"]["quote"])
        child=deepcopy(parent)
        child["fact_id"]="synthetic-child"
        child["fact"]["focus"]="停止"
        child["action"]["action_id"]="synthetic-stop"
        child["action"]["focus"]=dict(start=63,end=65,text="停止")
        prior["facts"].append(child)
        out=engine.normalize(plan,prior)
        self.assertEqual(len([f for f in out["consequences"] if f["sample_id"]=="G10"]),5)
        self.assertEqual(out["embedded"][0]["parent_fact_id"],parent["fact_id"])
        evaluate.verify(out,engine.preview(plan,out))


if __name__=="__main__":
    main()
