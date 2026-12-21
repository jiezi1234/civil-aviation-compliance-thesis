"""Counterfactual checks for the development-only correction layer."""
import unittest
from copy import deepcopy

import caac_clause_current as current
import caac_clause_coverage as coverage
from check_caac_clause_pipeline import data,act,packet
from caac_whole_tasks import sg


def both(t,uses,acts):
    payload=data(t,uses,acts)
    original=deepcopy(payload)
    r=current.infer(packet(t),"verified",payload,payload)
    assert payload==original
    return r


def heads(d):
    return [c["event"]["focus"][2] for c in d["case"]["cards"]]


class Revision(unittest.TestCase):
    def test_two_readings_cannot_pick_the_wrong_occurrence(self):
        t="制作报告并报主管部门。"
        r=both(t,["行为"],[act(1,"制作"),act(1,"报",b="报主管部门")])
        self.assertEqual(heads(r),["制作","报"])
        self.assertEqual(r["case"]["cards"][-1]["event"]["focus"][0],t.rindex("报"))
        self.assertEqual(r["revision"]["edits"][0]["code"],"unique_phrase_anchor")
        self.assertEqual(r["coverage"]["reverse"][-1]["body"][2],"报主管部门")
        self.assertEqual(len(r["coverage"]["decisions"]),4)
        self.assertFalse(r["case"]["cards"][-1]["human_approval"])

    def test_ambiguous_phrase(self):
        for phrase in ["报","报主管部门","先报主管部门再报主管部门","报其他部门"]:
            r=both("先报主管部门再报主管部门。",["行为"],[act(1,"报",b=phrase)])
            self.assertFalse(heads(r))

    def test_cross_piece_phrase(self):
        r=both("制作报告并报，主管部门核实。",["行为","行为"],[act(1,"报",b="报，主管部门"),act(2,"核实")])
        self.assertEqual(heads(r),["核实"])

    def test_ambiguous_nonoperative(self):
        r=both("报告中含有快报。",["材料"],[act(1,"报",b="快报")])
        self.assertFalse(heads(r))

    def test_method_cut(self):
        t="可以通过系统登记，也可填写申请书，通过邮寄、传真等方式提交。"
        r=both(t,["行为","行为","方式","行为"],[act(1,"登记","可"),act(2,"填写","可"),
                  act(3,"邮寄","可"),act(4,"传真","可"),act(4,"提交","可")])
        self.assertEqual(heads(r),["登记","填写","提交"])
        self.assertTrue(all(not any(c in v["span"][2] for c in "，；。")for v in r["revision"]["nominal_regions"]))

    def test_modal_not_marker(self):
        self.assertFalse(current.regions("可以填写申请书等方式办理。"))
        self.assertFalse(current.regions("可以通过处置方案，应当明确起飞方式并报备。"))

    def test_not_arbitrary_distance(self):
        t="应当通过系统提交资料。主管单位采用在线方式答复。"
        r=both(t,["行为","行为"],[act(1,"提交"),act(2,"答复")])
        self.assertEqual(heads(r),["提交","答复"])

    def test_measure_examples(self):
        t="经营人应当采取加固、抢修等必要措施，排除危险。"
        r=both(t,["行为","方式","行为"],[act(1,"采取"),act(1,"加固"),act(2,"抢修"),act(3,"排除")])
        self.assertEqual(heads(r),["采取","排除"])
        self.assertIn("measure_example",[r["code"]for r in r["revision"]["edits"]])

    def test_no_generalized_measure_ban(self):
        r=both("应当修理、检查设备并制定措施。",["行为","行为"],[act(1,"修理"),act(2,"检查"),act(2,"制定")])
        self.assertEqual(heads(r),["修理","检查","制定"])

    def test_proposal_content(self):
        t="监督部门提出警告、暂停等处理建议。"
        r=both(t,["行为","对象"],[act(1,"提出"),act(1,"警告"),act(2,"暂停")])
        self.assertEqual(heads(r),["提出"])
        self.assertIn("proposal_content",[x["code"]for x in r["revision"]["edits"]])

    def test_real_disposition_not_proposal(self):
        t="监督部门提出建议。管理局应当暂停许可。"
        r=both(t,["行为","后果"],[act(1,"提出"),act(2,"暂停","应","后果")])
        self.assertEqual(heads(r),["提出","暂停"])

    def test_unrelated_choice_retained(self):
        t="应当修复或者更换。可以通过系统登记，采用邮寄方式提交。"
        r=both(t,["行为","行为","行为"],[act(1,"修复"),act(1,"更换"),act(2,"登记","可"),act(3,"提交","可")])
        self.assertEqual(r["case"]["groups"][0]["operator"],"或")
        self.assertTrue(all(not c["standalone"] for c in r["case"]["cards"][:2]))

    def test_whole_predicate(self):
        t="单位应制定颁行管理制度。"
        r=both(t,["行为"],[act(1,"制定颁行",b="制定颁行管理制度",d=["管理制度"])])
        self.assertEqual(heads(r),["制定颁行"])
        self.assertEqual(r["revision"]["edits"][0]["code"],"preserve_proposed_predicate")

    def test_exempt_and_declined_release(self):
        d=both("申请人无需提供许可证。",["行为"],[act(1,"提供","禁")])
        c=d["case"]["cards"][0]
        self.assertTrue(c["exemption"])
        self.assertFalse(c["triage"]["publish"])
        self.assertFalse(d["revision"]["prior_approvals_reused"])
        self.assertEqual(d["issued"],0)

    def test_replay_contract(self):
        t="记录报告并报值班员。"
        r=both(t,["行为"],[act(1,"报",b="报值班员")])
        self.assertTrue(r["local_request"])
        self.assertEqual(r["frozen_stages"]["dual"],[])
        self.assertEqual(heads(r),["报"])
        coverage.check(t,r,r["case"],r["coverage"],list(r["readings"]))
        self.assertEqual(len(r["revision"]["frozen_sha256"]),64)
        r["case"]["cards"][0]["event"]["focus"]=[2,3,"报"]
        with self.assertRaises(sg.Invalid):
            coverage.check(t,r,r["case"],r["coverage"],list(r["readings"]))


if __name__=="__main__":
    unittest.main()
