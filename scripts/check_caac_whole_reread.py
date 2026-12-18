"""No external calls. All checks here are synthetic, transient and cannot create approvals."""
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import caac_whole_graph as graph
import caac_whole_pipeline as pipeline
import caac_whole_reread as rr
from caac_whole_tasks import sg, ctx


def sample(form,tag="待定",all_proof=False):
    template=rr.blank(form)
    for a,x in zip(template["checks"],form["records"],strict=True):
        c=x["claim"]
        proofs=[list(s) for s in rr.obligations(c)] if all_proof else [["T",*c["event"]["focus"]]]
        a.update(verdict=tag,reason="结构测试，合成意见。",evidence=proofs)
    return template


class Reread(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases=graph.load()["cases"]
        cls.report=ctx.read(rr.REPORT)
        cls.form=rr.current(cls.cases["Q11"])

    def test_all_evidence_reproduces(self):
        self.assertEqual(rr.build(),self.report)
        self.assertEqual(self.report["counts"],dict(six_roles_equal=14,roles_differ=68,multiple=5,no_exact_anchor=64))
        self.assertEqual(self.report["modal_issues"],dict(conflicts_with_blind=2,unresolved=1))
        self.assertEqual(self.report["same_six_and_mode"],12)
        self.assertEqual(self.report["revised"],132)
        self.assertEqual(self.report["reviews_of_new_forms"],0)

    def test_qualified_permission(self):
        c=self.cases["Q20"]["cards"][0]
        record=self.report["cases"]["Q20"]["items"][c["id"]]
        self.assertEqual(record["state"],"six_roles_equal")
        self.assertFalse(record["mode_equal"])
        self.assertEqual(record["modal_disagreement"]["adjacent_cue"][2],"方可")

    def test_missing_modality(self):
        c=self.cases["Q03"]["cards"][0]
        record=self.report["cases"]["Q03"]["items"][c["id"]]
        self.assertEqual(record["modal_disagreement"]["status"],"unresolved")

    def test_mode_negation(self):
        for text in ["并非应当报告","未必应当报告","是否应当报告","不应当报告"]:
            a=text.index("应当")
            r=rr.modal_issue(text,dict(focus=[a+2,a+4,"报告"],cue=[a,a+2,"应当"],mode="应"),"禁")
            self.assertEqual(r["status"],"unresolved")

    def test_cue_must_be_local(self):
        r=rr.modal_issue("可以申请，登记。",dict(focus=[5,7,"登记"],cue=[0,2,"可以"],mode="可"),"应")
        self.assertIsNone(r["adjacent_cue"])

    def test_blind_source_only(self):
        a=rr.source_only(self.cases["Q18"])
        self.assertEqual(set(a["X"]),{"X1","X2"})
        self.assertEqual(set(a),{"T","X","unit","carrier","title","label","links"})
        self.assertFalse(any(v["kind"]=="neighbour" for v in a["links"]))

    def test_clean_comparison(self):
        for case in self.cases.values():
            text=sg.pack(rr.current(case))
            for key in ("review","votes","triage","human_approval","barriers","expected","previous",
                        "blind","repairs","control","grades","act_votes","group_votes","changes"):
                self.assertNotIn('"'+key+'":',text)

    def test_proof_can_cover_every_span(self):
        for c in self.cases.values():
            form=rr.current(c)
            trial=rr.validate(form,sample(form,"支持",True))
            self.assertEqual(trial["issued"],0)
            self.assertFalse(trial["independently_signed"])
            self.assertFalse(trial["version_confirmed"])
            self.assertTrue(all(v["state"]=="opinion_only" for v in trial["checks"].values()))

    def test_old_opinions_do_not_change_form(self):
        c=deepcopy(self.cases["Q11"])
        c["cards"][0].update(review={},triage={},blind={},flags=[],barriers=[])
        self.assertEqual(rr.current(c),self.form)

    def test_tampered_form_does_not_bind(self):
        fake=deepcopy(self.form)
        fake["records"][-1]["claim"]["exceptions"].clear()
        with self.assertRaisesRegex(sg.Invalid,"Changed form"):
            rr.validate(fake,sample(fake))

    def test_stale_answer(self):
        c=deepcopy(self.cases["Q11"])
        c["cards"][-1]["exceptions"][0]["target"]=c["cards"][-1]["exceptions"][0]["untouched"]
        with self.assertRaisesRegex(sg.Invalid,"Mismatched"):
            rr.validate(rr.current(c),sample(self.form))

    def test_cross_article(self):
        with self.assertRaises(sg.Invalid):
            rr.validate(rr.current(self.cases["Q07"]),sample(self.form))

    def test_partial_support_local_to_claim(self):
        test=sample(self.form,"支持",True)
        orig=self.form["records"][-1]["claim"]
        outsider=orig["exceptions"][0]["untouched"]
        test["checks"][-1]["evidence"]=[["T",*orig["event"]["focus"]]]
        result=rr.validate(self.form,test)
        left,middle,last=result["checks"].values()
        self.assertFalse(left["coverage_gaps"] or middle["coverage_gaps"])
        self.assertEqual(last["state"],"insufficient_evidence")
        self.assertIn(["T",*outsider],last["coverage_gaps"])

    def test_non_target_does_not_cover_current_clause(self):
        form=rr.current(self.cases["Q09"])
        test=sample(form,"可省",True)
        test["checks"][0]["evidence"]=[p for p in test["checks"][0]["evidence"] if p[0]!="T"]
        row=next(iter(rr.validate(form,test)["checks"].values()))
        self.assertEqual(row["state"],"insufficient_evidence")

    def test_fabricated_quote(self):
        v=sample(self.form)
        v["checks"][0]["evidence"][0][-1]="错误引文"
        with self.assertRaisesRegex(sg.Invalid,"Unanchored span"):
            rr.validate(self.form,v)

    def test_unknown_vote(self):
        for key,value in [("verdict","同意发布"),("reason"," "),("id",False),("approval",True),
                          ("evidence",[["T",True,2,"第"]]),("evidence",[])]:
            v=sample(self.form)
            v["checks"][0][key]=value
            with self.subTest(key=key),self.assertRaises(sg.Invalid):
                rr.validate(self.form,v)

    def test_missing_or_duplicated(self):
        v=sample(self.form)
        v["checks"][1]=v["checks"][0]
        with self.assertRaisesRegex(sg.Invalid,"duplicate"):
            rr.validate(self.form,v)
        v["checks"].pop()
        with self.assertRaisesRegex(sg.Invalid,"Incomplete"):
            rr.validate(self.form,v)

    def test_omission_only_on_target(self):
        v=sample(self.form)
        v["possible_omissions"]=[["X1",*self.cases["Q11"]["context"]["X1"]["span"]]]
        with self.assertRaisesRegex(sg.Invalid,"target text"):
            rr.validate(self.form,v)

    def test_omission_retained_without_promotion(self):
        v=sample(self.form)
        v["possible_omissions"]=[["T",*self.cases["Q11"]["cards"][1]["event"]["focus"]]]
        r=rr.validate(self.form,v)
        self.assertEqual(r["omissions"],v["possible_omissions"])
        self.assertEqual(r["issued"],0)

    def test_local_manual_form(self):
        c=ctx.read(ctx.CONTEXT)["cases"]["Q05"]
        primary={"rules":[dict(s=["运营人"],m="应",via="明示",cue=["应当",1],
                               acts=[dict(h="制定",b="制定航空安保方案")])]}
        def invoke(args):
            out=StringIO()
            with patch.object(pipeline,"packet",return_value=c),patch("sys.stdout",out),\
                    patch("sys.argv",["pipeline","--unit",c["T"]["unit_id"],"--primary",str(src),*args]):
                pipeline.main()
            return rr.strict.parse(out.getvalue())
        with TemporaryDirectory() as d:
            src=Path(d)/"primary.json"
            src.write_bytes(sg.pack(primary).encode())
            form=invoke(["--review-form"])
            self.assertEqual(rr.blank(form),invoke(["--review-blank"]))
            self.assertEqual(form["records"][0]["claim"]["event"]["focus"][2],"制定")
            reply=Path(d)/"response.json"
            reply.write_bytes(sg.pack(sample(form)).encode())
            output=invoke(["--review-reply",str(reply)])
            self.assertEqual(output["issued"],0)


if __name__=="__main__":
    unittest.main()
