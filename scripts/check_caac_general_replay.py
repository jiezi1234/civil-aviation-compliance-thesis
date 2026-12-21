"""Regression coverage on sealed artifacts including negative tests. Zero network access."""
from collections import Counter
from contextlib import nullcontext, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import unittest
from unittest.mock import patch

import caac_general_verify as audit
import caac_general_compare as compare
import caac_general_robust as robust
import caac_general_controls as control
import caac_general_reader as reader
import caac_general_run as drive
import caac_general_sample as sample
import caac_general_score as score
import caac_general_stress as stress
from caac_general_lock import sg, ctx


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        audit.sealed()
        cls.cases=drive.inputs()
        cls.panel=ctx.read(sample.PANEL)["entries"]
        cls.answers=ctx.read(score.pred.PREDICTED)
        cls.results=ctx.read(score.REPORT)
        cls.refs={r["sample_id"]:r["reference"] for r in ctx.read(score.reference.REFERENCE)["samples"]}
        cls.output=score.events(cls.answers)
        cls.readings=reader.dataset()

    def test_new_file_manifest(self):
        self.assertEqual(len(self.panel),30)
        for k in ("source","family","file_sha","unit_id","body_sha256"):
            self.assertEqual(len({e[k] for e in self.panel}),30)

    def test_quotas(self):
        self.assertEqual(Counter(x["stratum"] for x in self.panel),dict.fromkeys(sample.FILTERS,5))
        for kind in sample.FILTERS:
            self.assertEqual(Counter(x["channel"] for x in self.panel if x["stratum"]==kind),sample.TARGET)

    def test_visible_only_same_carrier(self):
        for c in self.cases.values():
            for x in c["context"].values():
                self.assertEqual(x["file_sha256"],c["T"]["file_sha256"])
                self.assertEqual(x["doc_version_id"],c["T"]["doc_version_id"])

    def test_limits(self):
        self.assertTrue(all(len(c["context"])<=4 for c in self.cases.values()))
        self.assertTrue(all(sum(len(x["span"][2]) for x in c["context"].values())<=1150 for c in self.cases.values()))

    def test_stored_original_text(self):
        self.assertEqual(audit.source_match(self.readings),dict(pdf=19,html=11,pdf_pages=24))

    def test_reader_mismatch(self):
        sample_item=deepcopy(self.readings["G02"])
        sample_item["source"]=sample_item["source"].replace("无需","必须")
        with self.assertRaises(sg.Invalid):
            audit.source_match({"G02":sample_item})

    def test_reference_matches_input(self):
        self.assertEqual(ctx.read(score.reference.REFERENCE),score.reference.build())
        self.assertEqual(ctx.read(score.reference.CONTROLS),control.build(self.cases))
        self.assertEqual(len(self.refs),len(self.panel))
        self.assertEqual(sum(map(len,self.refs.values())),137)

    def test_prompt_isolation(self):
        for n in (0,1):
            jobs,_=drive.jobs_for(n,self.cases)
            for job in jobs:
                data=json.loads(job["body"]["messages"][1]["content"])
                s=job["sid"].split("/")[0]
                self.assertEqual(data["T"],self.cases[s]["T"]["span"][2])
                self.assertFalse(set(data)&{"samples","sample_id","reference","positive","negative","expected","note"})
                self.assertNotIn(ctx.read(score.reference.CONTROLS)[s]["question"],sg.pack(data))
                if n==0:
                    self.assertLessEqual(set(data),{"T","标题","X","检索线索","仅引用下列区间内原文，位置从0起且不含右端"})

    def test_response_replay(self):
        self.assertEqual(self.answers,score.pred.build())
        self.assertEqual(self.answers["changed_with_votes"],[])

    def test_no_probe_input_to_production(self):
        work,ids=drive.questions(self.cases)
        regular,_=drive.jobs_for(1,self.cases)
        self.assertTrue(set(ids).isdisjoint(j["sid"] for j in regular))
        self.assertEqual(len(work),60)
        for j in work:
            data=json.loads(j["body"]["messages"][1]["content"])
            self.assertEqual(set(data),{"T","题目"})
            self.assertEqual(len(data["题目"]),1)
            self.assertEqual(set(data["题目"][0]),{"id","问题","说法"})
            self.assertEqual(j["body"]["messages"][0]["content"],drive.val.focus.PROMPT)

    def test_changed_request(self):
        work,_=drive.jobs_for(0,self.cases)
        self.assertEqual(drive.manifest(0,work,{}),ctx.read(drive.PLANS[0]))
        work[0]["body"]["temperature"]=1
        self.assertNotEqual(drive.manifest(0,work,{}),ctx.read(drive.PLANS[0]))

    def test_reject_repeated_live(self):
        with patch.object(drive.engine,"live",side_effect=AssertionError("Cannot send live calls")), \
             patch.object(drive.task.batch,"exclusive",return_value=nullcontext()), \
             redirect_stdout(StringIO()), \
             self.assertRaises(sg.Invalid):
            drive.stage(0,live=True)

    def test_stage_exclusivity(self):
        with self.assertRaises(sg.Invalid):
            drive.stage(1,register=True,live=True)

    def test_bad_preseal(self):
        with patch.object(drive,"PRE_SHA","0"*64), self.assertRaises(sg.Invalid):
            drive.inputs()

    def test_cost_reconciliation(self):
        _,jobs,_=drive.replay()
        self.assertEqual(len(jobs),len(set(j["id"] for j in jobs)))
        cost=score.audit_budget(jobs)
        self.assertEqual(cost,ctx.read(score.COST))
        self.assertEqual(cost["finish"],dict(stop=205))
        self.assertEqual(cost["held"],0)
        self.assertLessEqual(cost["estimated_peak"],cost["limit"])
        self.assertEqual(sum(ctx.read(p)["paid"] for p in drive.RECORDS),cost["paid"])

    def test_governance(self):
        self.assertEqual(score.pred.pipe.gate.block_release(self.answers),114)
        clone=deepcopy(self.answers)
        clone["cases"]["G27"]["cards"][0]["human_approval"]=True
        with self.assertRaises(sg.Invalid):
            score.pred.pipe.gate.block_release(clone)

    def test_evidence_positions(self):
        self.assertEqual(sum(audit.old.verify_case(s,c,self.cases[s]) for s,c in self.answers["cases"].items()),114)

    def test_character_level_recount(self):
        audit.recount(self.refs,self.output,self.results["grades"])

    def test_inflated_grade_rejected(self):
        suspect=deepcopy(self.results["grades"])
        suspect["totals"]["final"]["action"]["tp"]+=1
        with self.assertRaises(sg.Invalid):
            audit.recount(self.refs,self.output,suspect)

    def test_empty_reference_kept(self):
        empty={s for s,x in self.refs.items() if not x}
        self.assertEqual(empty,{"G01","G12","G29","G30"})
        self.assertTrue(all(self.output["final"][s] for s in empty))

    def test_decision_disagreements(self):
        x=self.results["reviewer"]
        self.assertEqual((x["correct"],x["paired"],x["usable"]),(57,27,60))
        self.assertEqual((x["results"]["matrix"]["supported"]["reject"],
                          x["results"]["matrix"]["unsupported"]["accept"]),(2,1))

    def test_no_exceptions_matched(self):
        self.assertEqual(self.results["grades"]["totals"]["final"]["exceptions"]["tp"],0)

    def test_subject_actual_raw_mismatch(self):
        cases=self.output["final"]["G23"]
        self.assertEqual([s[2] for x in cases if x["focus"][2]=="审批" for s in x["actors"]],["联合审定工作小组"])

    def test_missing_exemption_remains_visible(self):
        x=[v for v in self.output["final"]["G27"] if v["focus"][2]=="提供"]
        self.assertEqual([v["mode"]for v in x],["应","禁"])
        self.assertEqual(len(x[0]["materials"]),2)

    def test_no_role_rescoring_by_reader(self):
        self.assertEqual(reader.render(self.readings),reader.HTML.read_bytes())
        self.assertEqual(reader.concise(),ctx.read(reader.SUMMARY))

    def test_reader_escapes_markup(self):
        payload=reader.render({"s":"</script><img src=x onerror='evil()'>"})
        self.assertNotIn(b"</script><img",payload)

    def test_external_only_official(self):
        for value in ("file:///tmp/x","http://localhost/","javascript:foo","https://abc.gov.cn.example.com/a"):
            with self.assertRaises(sg.Invalid):
                reader.clean_link(value)
        self.assertEqual(reader.clean_link("https://hd.caac.gov.cn/"),"https://hd.caac.gov.cn/")

    def test_renumbering(self):
        interventions=ctx.read(stress.REPORT)["interventions"]
        self.assertFalse(interventions["G"]["observed_differences"]["renamed"])
        self.assertFalse(interventions["seen"]["observed_differences"]["renamed"])

    def test_whitespace_mapping(self):
        event=dict(focus=[2,5,"甲 乙"],**{k:[] for k in stress.ROLES})
        new=stress.normalize_ref([event],"  甲 乙。")
        self.assertEqual(new[0]["focus"],[0,2,"甲乙"])
        self.assertEqual(event["focus"],[2,5,"甲 乙"])

    def test_no_comparison_on_unpaired_results(self):
        info=ctx.read(compare.REPORT)
        self.assertFalse(info["excluded"])
        self.assertEqual(len(info["rows"]),69)
        self.assertEqual(info["groups"]["G"]["totals"],self.results["grades"]["totals"])

    def test_length_bands_partition_both_positive_groups(self):
        info=ctx.read(compare.REPORT)
        bands=ctx.read(robust.REPORT)["complexity"]["by_count"]
        for group,counts in (("G",[8,10,8]),("seen",[21,7,3])):
            parts=bands[group]
            self.assertEqual([parts[k]["n"] for k in ("1–3","4–6","7+")],counts)
            expected=info["groups"][group+"_positive_in_length_band"]
            self.assertCountEqual([s for part in parts.values() for s in part["sids"]],expected["sids"])
            for stage in robust.STAGES:
                for metric in robust.METRICS:
                    for field in ("tp","fp","fn"):
                        self.assertEqual(sum(part["scores"][stage][metric][field] for part in parts.values()),
                                         expected["totals"][stage][metric][field])

    def test_leave_one_file_without_rescoring(self):
        old=self.results["grades"]
        trials=ctx.read(robust.REPORT)["influence"]["by_file"]
        self.assertEqual(set(trials),set(old["cases"]))
        for sid,subset in trials.items():
            for metric in robust.METRICS:
                for field in ("tp","fp","fn"):
                    self.assertEqual(subset[metric][field]+old["cases"][sid]["final"][metric][field],
                                     old["totals"]["final"][metric][field])

    def test_no_duplicated_or_empty_subset(self):
        for ids in ([],["G01","G01"]):
            with self.assertRaises(sg.Invalid):
                robust.summarize({},ids)

    def test_abstention_and_zero_hits_are_distinct(self):
        blank=ctx.read(robust.REPORT)["positive_without_hit"]
        self.assertEqual(blank["action"],["G06","G11","G18","G19"])
        self.assertEqual(len(blank["complete"]),16)
        self.assertTrue(all(self.output["final"][s] for s in blank["complete"]))


if __name__=="__main__":
    unittest.main()
