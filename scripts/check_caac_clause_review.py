"""Tests of the post-test inspection overlay. These examples are deliberately synthetic."""
from copy import deepcopy
import unittest

import caac_clause_review as review
import caac_clause_survey as study
from caac_whole_tasks import sg
from check_caac_clause_pipeline import packet,data,act,test_case


class PartialCoverage(unittest.TestCase):
    def notify(self):
        return test_case("通知申请人补正。",["行为"],[act(1,"通知",to=["申请人"])])

    def test_post_recipient_tail_is_only_a_question(self):
        d=self.notify()
        v=deepcopy(d)
        out=review.probe(d)
        self.assertEqual(d,v)
        self.assertEqual(out["counts"],{"recipient_tail":1})
        a=out["alerts"][0]
        self.assertEqual(a["evidence"],[5,7,"补正"])
        self.assertEqual(a["recipient"],[2,5,"申请人"])
        self.assertEqual(out["requests"],out["issued"])
        self.assertEqual(out["issued"],0)
        self.assertTrue(out["review_only"])
        self.assertEqual(len(d["case"]["cards"]),1)

    def test_never_duplicates_existing_action(self):
        d=test_case("通知申请人补正。",["行为"],[act(1,"通知",to=["申请人"]),act(1,"补正")])
        self.assertEqual(len(d["case"]["cards"]),2)
        self.assertFalse(review.probe(d)["alerts"])

    def test_second_clause_is_not_a_tail(self):
        d=test_case("通知申请人，补正材料。",["行为","行为"],
                    [act(1,"通知",to=["申请人"]),act(2,"补正")])
        self.assertFalse(review.probe(d)["alerts"])

    def test_document_role_is_not_an_unread_tail(self):
        d=test_case("送交负责人申请材料。",["行为"],
                    [act(1,"送交",to=["负责人"],d=["申请材料"])])
        self.assertTrue(d["case"]["cards"][0]["event"]["materials"])
        self.assertNotIn("recipient_tail",review.probe(d)["counts"])

    def test_cannot_assume_a_recipient(self):
        d=test_case("通知申请人补正。",["行为"],[act(1,"通知")])
        self.assertFalse(review.probe(d)["alerts"])

    def test_no_verb_guess_on_nominal_tail(self):
        d=test_case("通知申请人缴费单。",["行为"],[act(1,"通知",to=["申请人"])])
        self.assertEqual(review.probe(d)["alerts"][0]["evidence"][2],"缴费单")
        self.assertEqual([x["focus"][2]for x in d["coverage"]["reverse"]],["通知"])

    def test_dropped_tail_stays_visible(self):
        d=test_case("及时登记备案。",["行为"],[act(1,"登记备案")])
        check=review.probe(d)
        self.assertEqual(check["counts"],{"shortened_focus":1})
        self.assertEqual(check["alerts"][0]["evidence"],[4,6,"备案"])
        self.assertEqual(d["case"]["cards"][0]["event"]["focus"],[2,4,"登记"])

    def test_long_core_is_not_automatically_split(self):
        d=test_case("进行监督检查。",["行为"],[act(1,"监督检查")])
        check=review.probe(d)
        self.assertEqual(check["alerts"][0]["evidence"],[2,6,"监督检查"])
        self.assertEqual(check["counts"],{"long_focus":1})
        self.assertEqual(len(d["case"]["cards"]),1)
        self.assertFalse(review.probe(d,threshold=5)["alerts"])

    def test_quoted_title_stops_probe(self):
        d=test_case("告知代表《运行规范》。",["行为"],[act(1,"告知",to=["代表"])])
        self.assertFalse(review.probe(d)["alerts"])

    def test_review_program_combines_without_mutation(self):
        t="通知申请人补正。"
        req=data(t,["行为"],[act(1,"通知",to=["申请人"])])
        c=packet(t)
        result=review.infer(c,"example",req,req)
        self.assertEqual(result.pop("partial_check"),review.probe(result))
        self.assertEqual(result,review.current.infer(c,"example",req,req))

    def test_empty(self):
        d=test_case("本文件适用于民用机场。",["范围"])
        self.assertFalse(review.probe(d)["alerts"])

    def test_suspicious_coverage_rejected(self):
        d=self.notify()
        for k in ("span","node","i"):
            broken=deepcopy(d)
            broken["coverage"]["forward"][0][k]=None
            with self.assertRaises(sg.Invalid):
                review.probe(broken)

    def test_untraceable_and_released_rejected(self):
        for change in ("authority","issued","body","reverse","digest","hidden"):
            d=self.notify()
            if change=="authority":
                d["authority"]="published"
            if change=="issued":
                d["issued"]=1
            if change=="body":
                d["case"]["source"]["body_sha256"]="bad"
            if change=="reverse":
                d["coverage"]["reverse"]=[]
            if change=="digest":
                d["case"]["cards"][0]["claim_sha"]="bad"
            if change=="hidden":
                d["tree"]["leaves"][0]["items"]=[7]
            with self.assertRaises(sg.Invalid):
                review.probe(d)

    def test_wrong_threshold_rejected(self):
        d=self.notify()
        for n in (False,0,1,2.5,13):
            with self.assertRaises(sg.Invalid):
                review.probe(d,threshold=n)

    def test_visibility_and_counts_must_agree(self):
        for k in ("decision_counts","counts"):
            d=self.notify()
            d["coverage"][k]={"unclassified":sum(d["coverage"][k].values())}
            with self.assertRaises(sg.Invalid):
                review.probe(d)
        d=self.notify()
        d["coverage"]["forward"][0].update(state="explained",limitations=[])
        d["coverage"]["counts"]={"explained":1}
        with self.assertRaises(sg.Invalid):
            review.probe(d)

    def test_stress_and_lettered_list(self):
        rows={"s":[dict(body_text="申请人应提交下列材料：（一）表格；（二）附件。",unit_id="i"),
                   dict(body_text="比例为1.25，详见《记录、核验》。",unit_id="j")]}
        z=study.stress(rows)
        self.assertEqual(z["files"],1)
        self.assertEqual(z["counts"]["articles"],2)
        self.assertEqual(z["counts"]["lists"],1)
        self.assertEqual(z["list_types"],{"materials":1})
        self.assertEqual(z,study.stress(deepcopy(rows)))


if __name__=="__main__":
    unittest.main()
