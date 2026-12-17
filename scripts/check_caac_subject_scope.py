"""Offline counterexamples, provenance checks and three-panel regression."""
from copy import deepcopy
import json
import unittest

import caac_scope_patterns as pat
import caac_subject_scope as subject
import caac_subject_eval as report


def seg(text,offset=23):
    return dict(start=offset,end=offset+len(text),text=text)


def find(s,word,last=False):
    x=(s["text"].rindex(word) if last else s["text"].index(word))+s["start"]
    return pat.term(s,x,x+len(word))


def exercise(t):
    s=seg(t)
    return pat.recurring(s,find(s,"组织"),find(s,"组织",True))


class ScopeExamples(unittest.TestCase):
    first="运输企业应当每三年组织一次客舱安全综合性演练。"
    bridge="综合性演练可以与其他演练一并进行。"
    next="每年不定期组织客舱安全专项演练。"

    def test_repeated_duty(self):
        cues=exercise(self.first+self.next)
        self.assertEqual([c["text"] for c in cues[:2]],["每三年","每年不定期"])

    def test_neutral_sentence(self):
        self.assertIsNotNone(exercise(self.first+self.bridge+self.next))

    def test_reject_unrelated_activity(self):
        self.assertIsNone(exercise(self.first+self.next.replace("客舱安全","机坪应急")))
        self.assertIsNone(exercise(self.first+self.next.replace("演练","培训")))

    def test_intervening_new_subject(self):
        self.assertIsNone(exercise(self.first+"地面服务单位应当承担演练任务。"+self.next))
        self.assertIsNone(exercise(self.first+"其他单位"+self.next))

    def test_explicit_delegation(self):
        self.assertIsNone(exercise(self.first.replace("。","，改由其他部门组织。")+self.next))

    def test_subject_after_statement(self):
        self.assertIsNone(exercise(self.first+"由服务单位"+self.next))

    def test_reset_at_paragraph(self):
        self.assertIsNone(exercise(self.first+"\n"+self.next))

    def test_no_chaining(self):
        self.assertIsNone(exercise(self.first+self.bridge*2+self.next))

    def test_two_time_cues_required(self):
        self.assertIsNone(exercise(self.first.replace("每三年","及时")+self.next))
        self.assertIsNone(exercise(self.first+self.next.replace("每年不定期","及时")))

    def test_parenthesis_requires_bare_coordination(self):
        s=seg("编制、发布并更新")
        heads=[find(s,x) for x in ("编制","发布","更新")]
        self.assertTrue(pat.bare_chain(s,s["start"],s["end"],heads))
        s=seg("编制、另由甲单位发布")
        self.assertFalse(pat.bare_chain(s,s["start"],s["end"],[find(s,x) for x in ("编制","发布")]))

    def test_physical_offsets(self):
        s=seg("证据")
        for a,b in ((22,24),(23,26),(23,23)):
            with self.assertRaises(ValueError):
                pat.term(s,a,b)


class SanctionExamples(unittest.TestCase):
    base="运输企业违反本办法第九条，未按规定办理备案的，由监管部门警告；"
    fine="情节严重的，处以罚款。"
    referral="构成犯罪的，依法向司法机关移送。"
    priority="但是法律、行政法规另有规定的，从其规定。"

    def parse(self,tail):
        s=seg(self.base+tail)
        heads=[find(s,x) for x in ("警告","处以","吊销","移送") if x in s["text"]]
        c=pat.common_trigger(s,heads[0],[find(s,"运输企业违反本办法第九条"),find(s,"未按规定办理备案的")],
                             find(s,"监管部门"))
        self.assertIsNotNone(c)
        return pat.sanctions(s,heads,*c)

    def test_local_cues_do_not_backflow(self):
        rows,ex=self.parse(self.fine+self.referral)
        self.assertEqual([b.kind for b in rows],["base","severity","crime"])
        self.assertIsNone(rows[0].cue)
        self.assertEqual(rows[-1].destination["text"],"司法机关")
        self.assertIsNone(ex)

    def test_closing_exception(self):
        _,ex=self.parse(self.fine+self.priority)
        self.assertEqual(ex[0]["text"],"法律、行政法规另有规定的")
        self.assertEqual(ex[1]["text"],self.priority)

    def test_switch_of_authority(self):
        self.assertIsNone(self.parse("情节严重的，由行业主管部门处以罚款。"))

    def test_exception_unrelated_or_incomplete(self):
        self.assertIsNone(self.parse(self.fine+"但是本款不适用于境外企业。"))
        self.assertIsNone(self.parse(self.fine+"但是法律另有规定的。"))

    def test_no_independent_next_obligation(self):
        self.assertIsNone(self.parse(self.fine+"申请人应当提交相关材料。"))

    def test_no_unknown_branch(self):
        self.assertIsNone(self.parse("其他情况下，处以罚款。"))

    def test_no_switch_of_offender(self):
        self.assertIsNone(self.parse("因此造成事故且其他单位负有责任的，吊销许可证。"))

    def test_joint_accident_trigger(self):
        rows,_=self.parse("因此造成事故且运输企业负有责任的，吊销许可证。")
        self.assertEqual(rows[-1].cue["text"],"因此造成事故且运输企业负有责任的")

    def test_no_destination_guess(self):
        self.assertIsNone(self.parse(self.fine+"构成犯罪的，依法移送。"))

    def test_ambiguous_trigger(self):
        s=seg(self.base+self.fine)
        self.assertIsNone(pat.common_trigger(s,find(s,"警告"),[find(s,"未按规定办理备案的")],find(s,"监管部门")))
        self.assertIsNone(pat.common_trigger(s,find(s,"警告"),[find(s,"运输企业违反本办法第九条")],None))


class Regression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results={k:report.evaluate(k) for k in "NGH"}
        cls.plan,cls.original,cls.old_graph,_,_=report.load("N")
        cls.data,cls.g,cls.rows,cls.stats=cls.results["N"]

    def facts(self,sid):
        return sorted((f for f in self.results[sid[0]][0]["facts"] if
                       f.get("action") and f["sample_id"]==sid),key=lambda f:subject.head(f)["start"])

    def test_alias_and_exception(self):
        f=self.facts("N01")[0]
        self.assertEqual(f["fact"]["actors"],["国内航空运输承运人"])
        self.assertEqual(f["fact"]["exceptions"],["《民用航空法》另有规定的除外"])
        self.assertEqual(f["fact"]["conditions"],[])
        self.assertNotIn(subject.aid(f),self.data["condition_formulas"])

    def test_parenthesis(self):
        self.assertEqual([f["fact"]["actors"] for f in self.facts("N02")],[[]]*3+[["空管专业"]]*3)

    def test_qualified_person(self):
        self.assertEqual(self.facts("N24")[0]["fact"]["actors"],["与被评审单位有经济利益关系，可能影响公正评审的专家"])

    def test_independent_transfer(self):
        *prior,transfer=self.facts("N08")
        self.assertTrue(all(f["fact"]["recipients"]==["代表机构"] for f in prior))
        ids={subject.aid(f) for f in prior}
        parties=[d for d in self.data["role_decisions"] if d["action_id"] in ids and
                 d["role"]=="被处理" and d["status"]=="applies"]
        self.assertEqual([subject.span(d) for d in parties],[(5,9)]*3)
        self.assertEqual(transfer["fact"]["recipients"],["代表机构所在地公安机关"])
        node=self.g["action_nodes"][subject.aid(transfer)]
        self.assertFalse(any(x["from_node_id"]==node and x["relation_type"] in ("TARGETS_PARTY","NOTIFIES")
                             for x in self.g["graph"]["edges"]))
        self.assertIn("receiving_authority",[x["reason"] for x in self.g["withheld_roles"]])
        rec=next(v for v in self.g["consequences"] if v["action_id"]==subject.aid(transfer))
        self.assertEqual(rec["party"],[])
        self.assertEqual(rec["receiving_authority"][0]["start"],103)

    def test_branch_isolation(self):
        for sid,suffixes in (("N08",[[],[],["情节严重的"],["构成犯罪的"]]),
                              ("N09",[[],["情节严重的"]]+[["因此造成事故且维修单位负有责任的"]]*2)):
            facts=self.facts(sid)
            base=facts[0]["fact"]["conditions"]
            self.assertEqual(len(base),1)
            for f,tail in zip(facts,suffixes,strict=True):
                self.assertEqual(f["fact"]["conditions"],base+tail)
                self.assertEqual(self.g["condition_formulas"][subject.aid(f)]["logic"],"all")

    def test_shared_exception(self):
        for f in self.facts("N09"):
            self.assertEqual(f["fact"]["exceptions"],["法律、行政法规有规定的"])
            self.assertEqual(f["fact"]["recipients"],["维修单位"])
            self.assertEqual(f["status"],"multi")
            self.assertEqual(f["remaining"],[])
            node=self.g["action_nodes"][subject.aid(f)]
            edges=[x for x in self.g["graph"]["edges"] if x["from_node_id"]==node and x["relation_type"]=="EXCEPT_WHEN"]
            self.assertEqual(len(edges),1)

    def test_new_object(self):
        carrier,plate,fixed=self.facts("N12")
        self.assertEqual(carrier["fact"]["conditions"],["取得中华人民共和国国籍的民用航空器"])
        self.assertFalse(plate["fact"]["conditions"] or fixed["fact"]["conditions"])
        self.assertEqual(sum(x["rule"]=="switch" for x in self.data["scope_changes"]),2)

    def test_reference_changes_actor(self):
        school,student=self.facts("N13")
        self.assertEqual(school["fact"]["conditions"],[])
        self.assertEqual(school["fact"]["actors"],["驾驶员学校"])
        self.assertEqual(student["fact"]["actors"],["上述学员"])
        self.assertIn("exemption_modality_review",student["remaining"])
        self.assertNotIn(subject.aid(student),self.g["action_nodes"])

    def test_periodic_duty_and_new_party(self):
        first,organize,invite,combined,annual,last=self.facts("N15")
        self.assertEqual(annual["fact"]["actors"],first["fact"]["actors"])
        self.assertEqual(annual["fact"]["conditions"],[])
        self.assertEqual(annual["fact"]["times"],["每年不定期"])
        self.assertEqual(combined["fact"]["actors"],[])
        self.assertEqual(last["fact"]["actors"],["其他相关单位"])
        self.assertEqual(invite["fact"]["recipients"],["有关驻场单位"])
        self.assertFalse(organize["fact"]["recipients"])
        for f in (organize,invite):
            self.assertEqual(f["fact"]["conditions"],["根据实际情况"])

    def test_beneficiary_not_enforcer(self):
        for f in self.facts("N22"):
            self.assertEqual(f["fact"]["actors"],["赔偿义务机关"])
            self.assertEqual(f["fact"]["recipients"],["受害人"])
            self.assertEqual(f["field_support"]["recipients[0]"]["locations"],[[62,65]])

    def test_prior_holds_preserved(self):
        take,ensure=self.facts("N21")
        self.assertEqual(ensure["fact"]["actors"],take["fact"]["actors"])
        self.assertNotIn(subject.aid(ensure),self.g["action_nodes"])
        self.assertEqual(ensure["remaining"],["new_action_role_review"])
        self.assertEqual(self.stats["releases"],{"actors[0]":1,"exception_scope":4})

    def test_modifier_is_not_an_actor(self):
        rows=self.facts("G18")
        self.assertEqual([f["fact"]["actors"] for f in rows[:3]],[[],[],["招标人"]])

    def test_only_trigger_is_shared(self):
        work,submit=self.facts("H18")[4:6]
        self.assertEqual(work["fact"]["conditions"],submit["fact"]["conditions"])
        self.assertFalse(work["fact"]["actors"])
        self.assertEqual(submit["fact"]["actors"],["托运人"])

    def test_approval_limited_to_closure(self):
        close,notice=self.facts("H14")[-2:]
        self.assertIn("经批准后",close["fact"]["conditions"])
        self.assertEqual(notice["fact"]["conditions"],["机场管理机构拟关闭运输机场的"])

    def test_conflicted_selector_stays_held(self):
        for sid in ("N18","G01","G11","G14"):
            data,g,_,_=self.results[sid[0]]
            x=next(v for v in data["location_audit"] if v["sample_id"]==sid)
            self.assertEqual(x["reason"],"bad_selector")
            self.assertNotIn(x["fact_id"],{v["fact_id"] for v in data["subject_audit"]})

    def test_wrong_source_or_target(self):
        for field in ("body_sha256","doc_version_id","text"):
            plan=deepcopy(self.plan)
            plan[0][0]["targets"][0][field]="changed"
            with self.assertRaises(ValueError):
                subject.normalize(plan,self.original)

    def test_role_proof_must_match(self):
        old=deepcopy(self.original)
        next(d for d in old["role_decisions"] if d["sample_id"]=="N09")["start"]+=1
        with self.assertRaises(ValueError):
            subject.normalize(self.plan,old)

    def test_forged_branch_caught(self):
        data=deepcopy(self.data)
        row=next(x for x in data["penalty_scope"] if x["kind"]=="accident")
        row["evidence"]["local"]=row["evidence"]["common"]
        with self.assertRaises((ValueError,AssertionError,RuntimeError)):
            report.verify(self.plan,self.original,data,self.g)

    def test_no_change_to_other_fields(self):
        self.assertEqual(self.original["link_audit"],self.data["link_audit"])
        self.assertEqual(self.original["location_audit"],self.data["location_audit"])
        self.assertEqual(self.original["groups"],self.data["groups"])
        self.assertEqual(self.original["structural_context"],self.data["structural_context"])
        self.assertTrue(self.old_graph["action_nodes"].keys()<=self.g["action_nodes"].keys())

    def test_only_one_resolved_hold_is_cleared(self):
        before=deepcopy(self.original)
        row=next(f for f in before["facts"] if f["sample_id"]=="N15" and f["remaining"]==["actors[0]"])
        row["remaining"].append("other_restriction")
        data=subject.normalize(self.plan,before)
        after=next(f for f in data["facts"] if f["fact_id"]==row["fact_id"])
        self.assertIn("other_restriction",after["remaining"])
        self.assertEqual(after["status"],"hold")

    def test_ambiguous_agency_stops_transfer(self):
        old=deepcopy(self.original)
        f=next(f for f in old["facts"] if f["sample_id"]=="N08" and f["fact"]["focus"]=="移送")
        extra=deepcopy(next(d for d in old["role_decisions"] if d["fact_id"]==f["fact_id"] and
                            d["role"]=="被处理" and d["start"]==103))
        extra["role"]="执行"
        old["role_decisions"].append(extra)
        data=subject.normalize(self.plan,old)
        self.assertFalse(any(x["sample_id"]=="N08" for x in data["penalty_scope"]))

    def test_review_conflict_is_local(self):
        before=deepcopy(self.original)
        copy_rows=lambda bundle:[d for d in bundle["role_decisions"] if d["sample_id"]=="N08"]
        row=next(d for d in copy_rows(before) if d["role"]=="执行" and d["reason"]=="cross_sentence")
        row["reason"]="uncertain_scope"
        data=subject.normalize(self.plan,before)
        self.assertEqual(copy_rows(before),copy_rows(data))
        self.assertEqual(data["scope_conflicts"],[dict(fact_id=row["fact_id"],role="执行",reason="uncertain_scope")])
        self.assertEqual([p["sample_id"] for p in data["penalty_scope"]],["N09"]*4)
        self.assertFalse(any(x["sample_id"]=="N08" for x in data["subject_audit"]))

    def test_offline_replay_matches_pipeline(self):
        for k,(expected,_,_,_) in self.results.items():
            plan=report.load(k)[0]
            a,b,c,ledger=report.old.sources(k)
            result=subject.build(plan,report.read(a),report.read(b),report.read(c),ledger)
            self.assertEqual(json.loads(json.dumps(result)),json.loads(json.dumps(expected)))

    def test_scores_and_denominators(self):
        for prefix,tp,passes in (("",183,22),("anchored_",180,21),("admitted_",100,11)):
            stage=prefix+"after"
            self.assertEqual(self.stats[stage]["relation"]["tp"],tp)
            self.assertEqual(self.stats[stage]["relation"]["fn"],197-tp)
            self.assertEqual(sum(x["passed"] for x in self.stats["probes"][stage]),passes)
        self.assertEqual(self.stats["after_nodes"],53)
        self.assertEqual(self.stats["after"]["complete"]["tp"],64)

    def test_panels_do_not_lose_existing_matches(self):
        for _,_,_,stats in self.results.values():
            for prefix in report.STAGES:
                changes=stats[prefix+"role_delta"]
                self.assertEqual((changes["lost"],changes["introduced"]),(0,0))


if __name__=="__main__":
    unittest.main()
