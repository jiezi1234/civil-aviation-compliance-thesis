"""Generalization checks for the supplementary evidence. These checks never dispatch a request."""
from copy import deepcopy
import unittest

import caac_whole_diagnostics as d
from caac_whole_diagnostics import layers, ctx, sg, graph


def p(t,quote):
    start=t.index(quote)
    return [start,start+len(quote),quote]


def act(t,focus,actors,cue="应当",recipients=(),mode="应",conditions=()):
    return dict(focus=p(t,focus),actors=[p(t,z) for z in actors],cue=p(t,cue) if cue else None,
                recipients=[p(t,z) for z in recipients],mode=mode,conditions=[p(t,z) for z in conditions])


def source(t,*ev):
    return dict(source={"span":p(t,t)},cards=[dict(id=str(i),event=x) for i,x in enumerate(ev)])


def report(t):
    return source(t,act(t,"报告",["承运人"],recipients=["管理处"]),act(t,"提交",["承运人"]))


class Overlays(unittest.TestCase):
    def test_qualified(self):
        t="对持有执照的教员，包括兼职教员，均应登记。"
        a=p(t,"持有执照的教员")
        out=layers.restricted(t,a,[p(t,t[:t.rindex("，")])])
        self.assertEqual(out["head"][2],"教员")
        self.assertEqual(out["qualifier"][2],"持有执照的")
        self.assertEqual(out["examples"][2],"兼职教员")
        self.assertFalse(out["head_alone_sufficient"])

    def test_no_broadening_on_exception(self):
        t="对于持有执照的人员，包括学员但见习人员除外，均应登记。"
        self.assertIsNone(layers.restricted(t,p(t,"持有执照的人员"),[p(t,t.split("，均")[0])]))

    def test_conjunction_not_a_single_group(self):
        t="对于具备条件的企业和单位，包括分支机构，均应申请。"
        self.assertIsNone(layers.restricted(t,p(t,"具备条件的企业和单位"),[p(t,t.split("，均")[0])]))

    def test_no_bare_head_from_description(self):
        t="对于新建的企业，包括分支机构，均应申请。"
        self.assertIsNone(layers.restricted(t,p(t,"新建的企业"),[p(t,t.split("，均")[0])]))

    def test_local_if_and_prior_if(self):
        t="如果未通过，则退件。\n（1）说明理由。\n（2）如果需要，可组织培训。"
        x=layers.nested(t,p(t,"组织"),[p(t,"如果未通过"),p(t,"如果需要")])
        self.assertIsNone(x["inherited"])
        self.assertEqual(x["marker"][2],"（2）")
        self.assertEqual(x["local"][2],"如果需要")

    def test_new_section_ends_inheritance(self):
        for boundary in ("第二条","G.程序","F．培训"):
            t="如果未通过，则退件。\n"+boundary+"\n（1）如果有必要，安排演练。"
            self.assertIsNone(layers.nested(t,p(t,"安排"),[p(t,"如果未通过"),p(t,"如果有必要")]))

    def test_non_nested_condition(self):
        t="如果未到期，则通知。如果需要，另行提醒。"
        self.assertIsNone(layers.nested(t,p(t,"提醒"),[p(t,"如果未到期"),p(t,"如果需要")]))

    def test_proposed_direction_retains_uncertainty(self):
        c=report("承运人应当向管理处报告，并在五天内提交说明。")
        snap=deepcopy(c)
        row=layers.view(c)["1"]
        self.assertEqual(c,snap)
        v,=row["related"]
        self.assertEqual(v["proof"][2],"管理处")
        self.assertFalse(v["adds_recipient"])
        self.assertFalse(row["replaces_candidate"])

    def test_explicit_new_direction(self):
        for suffix in ("提交说明给科长","提交至上级","向科长提交报告","由其他人提交"):
            t="承运人应当向管理处报告，并"+suffix+"。"
            self.assertFalse(layers.view(report(t)))

    def test_separate_subjects_and_sentences(self):
        for gap in ("。随后","；并","，请当地企业","。监管人应当"):
            t="承运人应当向管理处报告"+gap+"提交说明。"
            self.assertFalse(layers.view(report(t)))
        c=report("承运人应当向管理处报告，并提交说明。")
        c["cards"][1]["event"]["actors"]=[]
        self.assertFalse(layers.view(c))

    def test_no_prohibition_leakage(self):
        for sep,n in [("、",2),("或",2),("。",0),("或复核时",0),("，但可以",0)]:
            t="检查员对结果不得修改"+sep+"删除。"
            c=source(t,*[act(t,k,["检查员"],"不得",mode="禁") for k in ("修改","删除")])
            self.assertEqual(len(layers.view(c)),n)

    def test_bare_negation(self):
        t="检查员不得篡改或删除资料。"
        c=source(t,*[act(t,k,["检查员"],"不得",mode="禁") for k in ("篡改","删除")])
        self.assertFalse(layers.view(c))

    def test_limit_in_place(self):
        t="人员不得在库房内吸烟。"
        e=act(t,"吸烟",["人员"],"不得",mode="禁")
        r,=layers.view(source(t,e))["0"]["related"]
        self.assertEqual(r["proof"],p(t,"在库房内"))
        e["conditions"].append(p(t,"在库房内"))
        self.assertFalse(layers.view(source(t,e)))

    def test_invalid_span(self):
        c=report("承运人应当向管理处报告，并提交说明。")
        c["cards"][0]["event"]["recipients"][0][2]="上级"
        with self.assertRaises(sg.Invalid):
            layers.view(c)

    def test_multisets(self):
        a=[3,5,"单位"]
        self.assertEqual(d.delta([a,a],[a]),[a])
        self.assertEqual(d.delta([a],[a,a]),[])

    def test_all_deltas(self):
        data=d.build()
        self.assertEqual(data,ctx.read(d.OUT))
        self.assertEqual(data["counts"]["Q"],dict(exact=71,partial=12,extra=2,absent=4))
        self.assertEqual(data["counts"]["W"],dict(exact=25,partial=3,absent=0))
        self.assertEqual(data["published"],0)
        self.assertEqual(sum(len(c["additional_scope"]) for c in data["cases"].values()),9)
        self.assertTrue(all(c["differences"] is None for s,c in data["cases"].items() if s.startswith("U")))

    def test_role_and_anchor_are_distinct(self):
        data=ctx.read(d.OUT)["cases"]
        for sid,kind in (("Q01","body"),("Q21","measure")):
            for missing in data[sid]["differences"]["absent"]:
                self.assertEqual(missing["elsewhere"][0]["matches"][0]["kind"],kind)

    def test_ambiguous_anchors(self):
        c=graph.load()["cases"]["Q01"]
        e=c["cards"][0]["event"]
        with self.assertRaisesRegex(sg.Invalid,"duplicate action anchors"):
            d.compare(c,[e,e],{})


if __name__=="__main__":
    unittest.main()
