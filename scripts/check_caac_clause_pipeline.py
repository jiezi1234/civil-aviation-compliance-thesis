"""Contrasts change one linguistic factor at a time. These are not independent evaluation cases."""
from copy import deepcopy
import unittest

from caac_whole_tasks import sg
import caac_clause_pipeline as pipe
import caac_clause_inputs as inputs
import caac_whole_gate as gate


def packet(t):
    return dict(T=dict(span=[0,len(t),t],title="虚拟测试规程",unit_id="test/01",
                       doc_version_id="test",file_sha256=sg.digest("carrier"),
                       body_sha256=sg.digest(t),authority="source_only"),
                context={},links=[],status="draft_only")


def act(i,h,mode="应",kind="要求",**fields):
    return dict(i=i,h=h,k=kind,m=mode,**fields)


def data(t,uses,acts=(),edges=None):
    leaves=inputs.tree.build(t)["leaves"]
    assert len(leaves)==len(uses)
    parts=[[x["i"],op,x["span"][2],(edges or {}).get(x["i"],[])] for x,op in zip(leaves,uses)]
    return dict(parts=parts,acts=list(acts))


def test_case(t,uses,acts=(),edges=None):
    payload=data(t,uses,acts,edges)
    return pipe.infer(packet(t),"test",payload,payload)


class Contrasts(unittest.TestCase):
    def test_alternatives(self):
        for w,expected in (("或者","或"),("和","且"),("并","且"),("或","或")):
            t="设施损坏的，应当修复"+w+"更换。"
            d=test_case(t,["条件","行为"],[act(2,"修复"),act(2,"更换")],{1:[2]})
            self.assertEqual(d["case"]["groups"][0]["operator"],expected)
            self.assertEqual([c["event"]["action_logic"]for c in d["case"]["cards"]],[expected,expected])
            self.assertFalse(any(c["standalone"]for c in d["case"]["cards"]))

    def test_lost_or(self):
        d=test_case("应当修复或者更换。",["行为"],[act(1,"修复")])
        self.assertTrue(d["recheck"])
        c=d["case"]["cards"][0]
        self.assertFalse(c["standalone"])
        self.assertIn("possible_choice",c["barriers"])

    def test_compound_reading(self):
        d=test_case("经营人应当修复或者更换。",["行为"],[act(1,"修复或者更换",s=["经营人"])])
        self.assertEqual([e["focus"][2] for e in d["stages"]["dual"]],["修复","更换"])
        self.assertTrue(all(e["action_logic"]=="或" and not e["actors"] for e in d["stages"]["dual"]))
        self.assertEqual(d["coverage"]["decision_counts"]["decomposed"],2)
        self.assertTrue(all(c["derived_from"] for c in d["coverage"]["decisions"] if c["channel"]=="rule"))

    def test_compound_object_not_split(self):
        d=test_case("申请人应当提交文件或证明。",["行为+材料"],[act(1,"提交文件或证明",d=["文件","证明"])])
        self.assertEqual(len(d["case"]["cards"]),1)
        self.assertFalse(d["case"]["groups"])

    def test_operative_and_material(self):
        t="应当提供许可证或者证明。"
        r=test_case(t,["行为+材料"],[act(1,"提供",d=["许可证","证明"])])
        self.assertFalse(r["case"]["groups"])
        self.assertEqual(len(r["case"]["cards"]),1)

    def test_conflicting_operator(self):
        for word,model,expected in [("或者","且","或"),("和","或","且")]:
            r=test_case("应当修复"+word+"更换。",["行为"],[
                act(1,"修复",g=1,op=model),act(1,"更换",g=1,op=model)])
            self.assertEqual(r["case"]["groups"][0]["operator"],expected)
            self.assertIn("operator_contradiction",r["case"]["cards"][0]["barriers"])

    def test_mixed_group(self):
        r=test_case("应当申请、报送或者备案。",["行为","行为"],[
            act(1,"申请"),act(2,"报送"),act(2,"备案")])
        self.assertEqual(r["case"]["groups"][0]["operator"],"复合")

    def test_mixed_obligations(self):
        r=test_case("应当备案。不得登记。",["行为","行为"],[
            act(1,"备案",g=1,op="或"),act(2,"登记","禁",g=1,op="或")])
        self.assertFalse(r["case"]["groups"])
        self.assertTrue(all("unresolved_group" in c["barriers"]for c in r["case"]["cards"]))

    def test_op_without_group(self):
        r=test_case("应当备案。",["行为"],[act(1,"备案",g=2,op="或")])
        self.assertIn("dangling_group",r["case"]["cards"][0]["barriers"])

    def test_list_work(self):
        r=test_case("申请人不得实施以下行为：（一）涂改；（二）伪造。",["总领","行为","行为"],
                    [act(1,"实施","禁"),act(2,"涂改","禁"),act(3,"伪造","禁")],{1:[2,3]})
        self.assertEqual([c["event"]["focus"][2]for c in r["case"]["cards"]],["涂改","伪造"])
        self.assertEqual(r["coverage"]["decision_counts"]["excluded"],2)

    def test_list_materials(self):
        t="申请人应当提交以下材料：（一）申请书；（二）登记证明。"
        d=test_case(t,["行为","材料","材料"],[act(1,"提交"),act(3,"登记")],{2:[1],3:[1]})
        cards=d["case"]["cards"]
        self.assertEqual(len(cards),1)
        self.assertEqual([v[2]for v in cards[0]["event"]["materials"]],["申请书","登记证明"])
        self.assertEqual(d["case"]["lists"][0]["attached"],cards[0]["id"])

    def test_list_conditions(self):
        t="有下列情形之一的，由主管部门予以处理：（一）未登记的；（二）未备案的。"
        r=test_case(t,["条件","后果","条件","条件"],[act(2,"处理","处罚","后果"),
              act(3,"登记"),act(4,"备案")],{1:[2],3:[2],4:[2]})
        self.assertEqual(len(r["case"]["cards"]),1)
        e=r["case"]["cards"][0]["event"]
        self.assertEqual(e["condition_logic"],"或")
        self.assertEqual([x[2]for x in e["conditions"]],["未登记的","未备案的"])
        self.assertEqual(r["case"]["lists"][0]["operator"],"或")

    def test_mixed_list(self):
        t="应当提交下列材料：（一）申请书；（二）证书缺失的，应当说明。"
        r=test_case(t,["行为","材料","条件","行为"],[act(1,"提交"),act(4,"说明")],{2:[1],3:[4]})
        self.assertEqual(len(r["case"]["cards"]),2)
        self.assertEqual(r["case"]["lists"][0]["reason"],"mixed_list")
        self.assertEqual(r["case"]["cards"][0]["event"]["materials"],[])

    def test_list_missing_item(self):
        t="应当开展以下工作：（一）登记；（二）检查。"
        r=test_case(t,["总领","行为","说明"],[act(2,"登记")])
        self.assertIn(3,[x["i"] for x in r["recheck"]])
        self.assertIn("incomplete_work_list",r["coverage"]["forward"][-1]["limitations"])

    def test_numbered_same_as_running(self):
        a=test_case("应承担以下工作：（一）登记；（二）复核。",["总领","行为","行为"],[
                    act(2,"登记"),act(3,"复核")])
        b=test_case("应登记、复核。",["行为","行为"],[act(1,"登记"),act(2,"复核")])
        self.assertEqual([x["focus"][2]for x in a["stages"]["primary"]],[x["focus"][2]for x in b["stages"]["primary"]])
        self.assertNotEqual([x["focus"]for x in a["stages"]["primary"]],[x["focus"]for x in b["stages"]["primary"]])

    def test_prohibition_v_exemption(self):
        for neg in ("不得","无需","无须","不必","不需要","不再需要","免于","免予","无需再"):
            r=test_case(neg+"提供证件。",["行为"],[act(1,"提供","禁")])
            c=r["case"]["cards"][0]
            self.assertEqual(c["exemption"],neg!="不得")
            if c["exemption"]:
                self.assertEqual(c["event"]["focus"][2],neg+"提供")
                self.assertNotIn(c["event"]["mode"],["应","禁"])
            else:
                self.assertEqual(c["event"]["mode"],"禁")

    def test_negated_standard(self):
        d=test_case("总数不受比例限制。",["例外+行为"],[act(1,"受","禁")])
        e=d["case"]["cards"][0]["event"]
        self.assertEqual(e["focus"][2],"不受")
        self.assertNotEqual(e["mode"],"禁")

    def test_unproven_permission(self):
        d=test_case("不得提交。",["行为"],[act(1,"提交","可")])
        self.assertEqual(d["case"]["cards"][0]["event"]["mode"],"未知")

    def test_discretionary_effect(self):
        d=test_case("对违法行为可以处以罚款。",["后果"],[act(1,"处以","可","后果")])
        e=d["case"]["cards"][0]["event"]
        self.assertEqual((e["kind"],e["mode"]),("后果","可"))

    def test_same_form_different_locations(self):
        d=test_case("先检查再检查。",["行为"],[act(1,["检查",1]),act(1,["检查",2])])
        cards=d["case"]["cards"]
        self.assertEqual(len({c["id"] for c in cards}),2)
        self.assertEqual([c["event"]["focus"][0] for c in cards],[1,4])

    def test_delegation(self):
        t="管理局应当督促其履行相应义务。"
        d=test_case(t,["行为"],[act(1,"督促",s=["管理局"],b="督促其履行相应义务")])
        a,b=d["case"]["cards"]
        self.assertEqual(b["parent"],a["id"])
        self.assertEqual(b["event"]["focus"][2],"履行")
        self.assertEqual(b["event"]["mode"],"未知")
        self.assertFalse(b["event"]["actors"])

    def test_declared_child(self):
        t="管理局可以委托服务机构办理。"
        d=test_case(t,["行为+子行为"],[act(1,"委托","可"),act(1,"办理","未知",p=[1,"委托"])])
        parent,child=d["case"]["cards"]
        self.assertEqual(child["parent"],parent["id"])
        self.assertEqual(child["event"]["mode"],"未知")

    def test_orphan_parent(self):
        d=test_case("督促申请人登记。",["子行为"],[act(1,"登记",p=[1,"督促"])])
        self.assertIn("unresolved_parent",d["case"]["cards"][0]["barriers"])

    def test_parent_cycle(self):
        d=test_case("办理后备案。",["行为"],[act(1,"办理",p=[1,"备案"]),act(1,"备案",p=[1,"办理"])])
        self.assertTrue(all(not c["parent"] and "parent_cycle" in c["barriers"] for c in d["case"]["cards"]))

    def test_definition_then_instruction(self):
        d=test_case("某设施是指相关设备。管理机构应当登记。",["定义","行为"],[act(2,"登记")])
        self.assertEqual([r["state"]for r in d["coverage"]["forward"]],["explained","action"])

    def test_true_empty(self):
        d=test_case("本规程所称设备是指仪器。",["定义"])
        self.assertEqual(d["coverage"]["empty"],"explicit_empty")

    def test_unknown_not_empty(self):
        for kind in ("未定","条件","行为","总领"):
            d=test_case("相关资料由其确认。",[kind])
            self.assertEqual(d["coverage"]["empty"],"unresolved")

    def test_unclassified_disagreement(self):
        t="设备应当检验。"
        a=data(t,["说明"])
        b=data(t,["行为"],[act(1,"检验")])
        d=pipe.infer(packet(t),"test",a,b)
        self.assertEqual(d["coverage"]["empty"],"unresolved")
        self.assertFalse(d["case"]["cards"])
        self.assertTrue(d["local_request"])

    def test_no_blind_union(self):
        t="申请书载明名称。"
        a=data(t,["材料"])
        b=data(t,["行为"],[act(1,"载明")])
        d=pipe.infer(packet(t),"test",a,b,b)
        self.assertFalse(d["case"]["cards"])
        self.assertEqual(d["coverage"]["decision_counts"],{"held":2})

    def test_local_helps_on_real_gap(self):
        t="管理部门应当调查。"
        a=data(t,["未定"])
        b=data(t,["行为"],[act(1,"调查")])
        d=pipe.infer(packet(t),"test",a,b,b)
        self.assertFalse(d["stages"]["dual"])
        self.assertEqual(len(d["stages"]["final"]),1)
        self.assertIn("single_provider_addition",d["case"]["cards"][0]["barriers"])

    def test_altered_head_no_role_copy(self):
        t="申请人应当申请登记。"
        a=data(t,["行为"],[act(1,["申请",2])])
        b=data(t,["行为"],[act(1,"申请登记",s=["申请人"])])
        d=pipe.infer(packet(t),"test",a,b)
        self.assertEqual(len(d["case"]["cards"]),1)
        self.assertEqual(d["case"]["cards"][0]["event"]["actors"],[])

    def test_two_way(self):
        t="应当登记。备案后，开始运行。"
        d=test_case(t,["行为","条件","行为"],[act(1,"登记"),act(1,"外来"),act(3,"运行")],{2:[3]})
        cov=d["coverage"]
        self.assertEqual(len(cov["decisions"]),6)
        self.assertEqual(len(cov["reverse"]),2)
        self.assertEqual(len(cov["forward"]),3)
        self.assertEqual(cov["forward"][1]["linked"],[cov["reverse"][1]["card"]])
        self.assertEqual(cov["decision_counts"]["invalid"],2)

    def test_primitives_not_recipient(self):
        t="管理局应当向申请人提供证件。"
        d=test_case(t,["行为"],[act(1,"提供",b="向申请人提供证件",to=["申请人","证件"])])
        self.assertEqual([x[2] for x in d["case"]["cards"][0]["event"]["recipients"]],["申请人"])


if __name__=="__main__":
    unittest.main()
