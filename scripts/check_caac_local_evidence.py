"""Offline checks for exact evidence, isolation and replay of the three panels."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import unittest

import caac_local_eval as report
import caac_local_evidence as engine
import caac_link_isolation as iso
import caac_quote_locator as loc

rr=iso.rr
read=report.read
HEADING="第六条　监督机构可以采取下列措施："


def example(item="复制台账",start=12):
    text=HEADING+"\n（一）查验设备；\n（二）"+item+"。"
    return dict(text=text,start=start,end=start+len(text))


def find(seg,quote,word="复制",cid="",candidates=None):
    row=dict(kind="要求",target="T1",quote=quote,focus=word,cid=cid)
    return loc.locate(seg,row,candidates or {},list(loc.frames(seg)))


class Fragments(unittest.TestCase):
    def setUp(self):
        self.seg=example()
        self.quote=HEADING+"\n（二）复制台账。"

    def test_unit_offsets(self):
        d=find(self.seg,self.quote)
        self.assertEqual(d["method"],"heading_item")
        self.assertEqual(d["focus"],dict(text="复制",start=42,end=44))
        self.assertEqual(d["frame"]["header"]["end"],29)
        self.assertEqual(d["primary"]["start"],39)

    def test_continuous_original(self):
        d=find(self.seg,"（二）复制台账。")
        self.assertEqual(d["method"],"contiguous")

    def test_omit_article_and_separator(self):
        d=find(self.seg,"监督机构可以采取下列措施： （二）复制台账")
        self.assertEqual(d["frame"]["header"]["start"],16)
        self.assertEqual(d["primary"]["text"],"（二）复制台账")

    def test_wrong_item_or_text(self):
        for q in (self.quote.replace("二","三"),self.quote.replace("台账","档案"),
                  self.quote.replace("机构","部门"),self.quote.replace("（二）",""),
                  self.quote.replace("复制","复 制"),self.quote.replace("台账。","…")):
            self.assertEqual(find(self.seg,q)["state"],"held")

    def test_gap_or_repeated_number(self):
        for n in ("三","一"):
            s=dict(self.seg,text=self.seg["text"].replace("二",n))
            self.assertFalse(list(loc.frames(s)))

    def test_repeated_quote(self):
        self.assertEqual(find(example("查验设备"),"查验设备","查验")["reason"],"repeated_quote")

    def test_ambiguous_fragments(self):
        s=self.seg["text"]+"\n"+self.seg["text"]
        d=find(dict(self.seg,text=s,end=len(s)+12),self.quote)
        self.assertEqual(d["state"],"held")

    def test_no_implicit_first_focus(self):
        d=find(example("复制表格并复制台账"),self.quote.replace("复制","复制表格并复制"))
        self.assertEqual(d["reason"],"ambiguous_focus")

    def test_selector_conflict(self):
        d=find(self.seg,self.quote,cid="T1.1",candidates={"T1.1":dict(target="T1",a=0,word="查验")})
        self.assertEqual(d["reason"],"bad_selector")
        self.assertEqual(d["literal_candidate"]["start"],42)

    def test_subject_switch(self):
        for prefix in ("改由监管部门","其他机构","申请人应当","机场管理局负责"):
            d=find(example(prefix+"复制台账"),self.quote.replace("复制",prefix+"复制"))
            self.assertEqual(d["reason"],"local_governor_uncertain")

    def test_explicit_actor_agreement(self):
        item=list(loc.frames(self.seg))[-1]
        self.assertTrue(loc.governs(self.seg,item,dict(actors=["监督机构"],conditions=[])))
        self.assertFalse(loc.governs(self.seg,item,dict(actors=["公司"],conditions=[])))

    def test_command_chain(self):
        s=example("询问当事人，要求其提交文件或者提供资料")
        term=list(loc.frames(s))[-1]["term"]
        pairs=list(loc.inner_actions(s,term))
        self.assertEqual([x[1]["text"] for x in pairs],["提交","提供"])
        self.assertEqual(loc.addressees(s,term,pairs[0][0])[0]["text"],"当事人")

    def test_other_modal_ends_command(self):
        s=example("要求其提交文件，申请人应当提供资料")
        self.assertFalse(list(loc.inner_actions(s,list(loc.frames(s))[-1]["term"])))

    def test_titles_and_bad_brackets(self):
        for item,n in (("《甲、乙》、档案",2),("《甲、乙】、档案",0),("文件、文件",0)):
            seg=dict(text=item,start=10,end=10+len(item))
            self.assertEqual(len(loc.split_sequence(seg,seg,"、")[0]),n)


class Reply(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        plan=report.previous.load("N")[0]
        cls.job=next(job for job,sid in plan if sid=="N14")
        base,acts,roles,cls.path=report.sources("N")
        cls.base=read(base)
        cls.record=next(r for r in read(roles) if r["sample_id"]=="N14")
        cls.inv=rr.rc.inventory(cls.job,rr.by_job(cls.base)[cls.job["job_id"]])
        with closing(rr.read_db(cls.path)) as db:
            cls.raw=iso.archived_reply(db,cls.job,"N14",cls.inv,cls.record)

    def pick(self,links,pending=None,inv=None):
        raw=json.dumps(dict(links=links,pending=pending or []))
        return iso.isolate(self.job,inv or self.inv,raw)["entries"]

    def test_real_failure(self):
        orig=rr.parse(self.job,self.inv,self.raw)
        self.assertEqual((len(orig[0]),len(orig[1])),(13,5))
        audit=iso.isolate(self.job,self.inv,self.raw)
        self.assertEqual(Counter(e["status"] for e in audit["entries"]),dict(eligible=2,invalid=5,withheld=11))

    def test_mixed_slots(self):
        entries=self.pick([[2,"渠道",[999,1,0,True,"1",1.0,None]]])
        self.assertEqual([e["slot"] for e in entries if e["status"]=="eligible"],[1])
        self.assertEqual(sum(e["reason"]=="action" for e in entries),6)

    def test_malformed_row(self):
        entries=self.pick([None,[],[2,"渠道",[]],[2,"渠道",[1]]])
        self.assertEqual([e["reason"] for e in entries],["shape"]*3+["validated"])

    def test_malformed_reply(self):
        for raw in ('{"links":[','{"links":[],"links":[]}',"[]",'{"links":[],"pending":1}',
                    '{"links":[],"other":[]}',"null",'{"pending":[]}'):
            self.assertEqual(iso.isolate(self.job,self.inv,raw)["state"],"blocked")

    def test_unknown_role_or_selector(self):
        entries=self.pick([[1,"未知",[1]],[True,"条件",[1]],[303,"条件",[1]],["评估","条件",[1]]])
        self.assertEqual([e["reason"] for e in entries],["role","candidate","candidate","unlocated_literal"])

    def test_deduplicate_by_offset(self):
        entries=self.pick([[2,"渠道",[1,1]],["目视等方式","渠道",[1]]])
        self.assertEqual([v["reason"] for v in entries],["validated","duplicate","duplicate"])

    def test_pending_veto(self):
        one=[[2,"渠道",[1]]]
        self.assertTrue(all(x["reason"]=="pending" for x in self.pick(one,one)))

    def test_conflicting_roles(self):
        entries=self.pick([[2,"渠道",[1]],[2,"内容",[1]]])
        self.assertTrue(all(x["reason"]=="role_conflict" for x in entries))

    def test_semantic_barriers(self):
        entries=self.pick([[3,"对象",[2]],[4,"对象",[2]],[6,"对象",[2]],[9,"条件",[9]]])
        self.assertEqual([e["reason"] for e in entries],
                         ["function_word","method_as_entity","different_sentence","validated"])

    def test_foreign_candidate(self):
        inv=deepcopy(self.inv)
        inv["candidates"][2]["target"]="T2"
        self.assertEqual(self.pick([[2,"渠道",[1]]],inv=inv)[0]["reason"],"foreign_candidate")

    def test_source_position(self):
        inv=deepcopy(self.inv)
        inv["candidates"][2]["start"]+=1
        self.assertEqual(self.pick([[2,"渠道",[1]]],inv=inv)[0]["reason"],"bad_position")
        inv=deepcopy(self.inv)
        inv["slots"][1]["start"]+=1
        self.assertEqual(self.pick([[2,"渠道",[1]]],inv=inv)[0]["reason"],"anchor_mismatch")

    def test_inventory_mismatch_blocks_only_failed_reply(self):
        records=read(report.sources("N")[2])
        plan=report.previous.load("N")[0]
        next(r for r in records if r["sample_id"]=="N14")["signature"]="changed"
        filtered,audit=iso.prepare(plan,self.base,records,self.path)
        self.assertEqual(audit["N14"]["reason"],"inventory_mismatch")
        self.assertEqual(filtered,records)

    def test_ledger_mismatch(self):
        bad=deepcopy(self.record)
        bad["rounds"][0]["key"]="changed"
        with closing(rr.read_db(self.path)) as db,self.assertRaisesRegex(ValueError,"record_mismatch"):
            iso.archived_reply(db,self.job,"N14",self.inv,bad)

    def test_truncation_blocks_complete_looking_json(self):
        with closing(rr.read_db(self.path)) as src,closing(sqlite3.connect(":memory:")) as db:
            src.backup(db)
            db.row_factory=sqlite3.Row
            bad=deepcopy(self.record)
            usage=bad["rounds"][0]["usage"]
            usage["finish"]="length"
            db.execute("UPDATE calls SET usage=? WHERE sample='N14'",(json.dumps(usage),))
            db.execute("UPDATE results SET record=? WHERE sample='N14'",(json.dumps(bad),))
            with self.assertRaisesRegex(ValueError,"incomplete_reply"):
                iso.archived_reply(db,self.job,"N14",self.inv,bad)


class Regression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan=report.previous.load("N")[0]
        cls.data,cls.graph,cls.rows,cls.stats=report.evaluate("N")

    def facts(self,sid):
        return [f for f in self.data["facts"] if f["sample_id"]==sid]

    def test_recovered_only_at_exact_offsets(self):
        self.assertEqual(self.stats["locations"],dict(held=1,recovered=4,embedded=2))
        self.assertEqual([engine.head(f)["start"] for f in self.facts("N19")],[40,64,71,83,113,116])

    def test_parent_preserved(self):
        parent=next(f for f in self.facts("N19") if f["fact"]["focus"]=="要求")
        children=[r for r in self.data["location_audit"] if r.get("parent_fact_id")==parent["fact_id"]]
        self.assertEqual([v["focus"] for v in children],["说明","提供"])
        self.assertEqual(parent["fact"]["recipients"],["当事人","有关人员"])

    def test_material_scope(self):
        items=self.facts("N19")
        self.assertTrue(all(len(f["fact"]["materials"])==5 and not f["fact"]["recipients"] for f in items[-2:]))
        self.assertTrue(all(not f["fact"]["materials"] for f in items[:-2]))

    def test_no_promotion_without_role_pass(self):
        nodes=self.graph["action_nodes"]
        self.assertEqual([f["fact"]["focus"] for f in self.facts("N19") if engine.aid(f) in nodes],["进入","检查"])

    def test_role_recovery_by_source(self):
        self.assertEqual(self.stats["sources"],dict(model_selection=2,local_condition=3,adjacent_scope=3))
        self.assertEqual([f["fact"]["focus"] for f in self.facts("N14") if f["status"]=="hold"],["确认"])
        self.assertEqual([v["slot"] for v in self.data["link_audit"]["N14"]["outcomes"]],list(range(1,10)))

    def test_no_scope_leak(self):
        terms=[f["fact"]["conditions"] for f in self.facts("N14")]
        self.assertEqual(terms[:2],[[],[]])
        self.assertEqual(terms[2:5],[terms[2]]*3)
        self.assertEqual(terms[5:],[terms[5]]*4)
        self.assertNotEqual(terms[2],terms[5])

    def test_missing_component(self):
        rows=deepcopy(self.facts("N14"))
        f=rows[2]
        seg=next(j for j,s in self.plan if s=="N14")["targets"][0]
        self.assertIsNotNone(engine.local_range(seg,f,rows))
        del f["field_support"]["qualifiers[2]"]
        self.assertIsNone(engine.local_range(seg,f,rows))

    def test_conflicting_literal_stays_held(self):
        audit=next(d for d in self.data["location_audit"] if d["sample_id"]=="N18")
        self.assertEqual((audit["state"],audit["reason"]),("held","bad_selector"))
        self.assertTrue(audit["literal_candidate"])
        self.assertEqual(audit["selector"]["text"],"保持")

    def test_anchored_subsets_keep_denominator(self):
        for name,hits in (("before",75),("anchored_before",74),("admitted_before",38),
                          ("after",79),("anchored_after",78),("admitted_after",48)):
            metric=self.stats[name]["action"]
            self.assertEqual((metric["tp"],metric["fn"]),(hits,79-hits))

    def test_group_probes_use_their_own_action_sets(self):
        probes=self.stats["probes"]
        self.assertEqual([sum(t["passed"] for t in probes[p+"after"]) for p in
                          ("","anchored_","admitted_")],[17,16,6])
        self.assertTrue(all(d["passed"] for d in probes["anchored_after"] if d["test"]=="group"))

    def test_displaced_focus_fails_validation(self):
        data=deepcopy(self.data)
        f=next(f for f in data["facts"] if f["sample_id"]=="N19")
        f["field_support"]["focus[0]"]["locations"][0][0]+=1
        with self.assertRaises((ValueError,AssertionError,RuntimeError)):
            report.anchored(self.plan,data)

    def test_stale_corpus(self):
        src={k:dict(v) for k,v in engine.al.source_rows(self.plan).items()}
        next(iter(src.values()))["body_text"]+="。"
        with self.assertRaisesRegex(ValueError,"Stale source"):
            engine.ma.ev.Index(src)

    def test_version_and_segment_binding(self):
        idx=engine.ma.ev.Index(engine.al.source_rows(self.plan))
        seg=self.plan[0][0]["targets"][0]
        for field in ("body_sha256","doc_version_id","text"):
            with self.assertRaisesRegex(ValueError,"Wrong target version"):
                idx.bind(dict(seg,**{field:"changed"}))

    def test_altered_primary(self):
        data=deepcopy(self.data)
        row=next(v for v in data["location_audit"] if v["state"]=="recovered")
        row["fragments"]["primary"]=row["fragments"]["header"]
        with self.assertRaises((ValueError,AssertionError,RuntimeError)):
            report.verify(self.plan,data,self.graph)

    def test_locked_reference(self):
        self.assertEqual(self.stats["changed_samples"],["N14","N19"])
        self.assertEqual(self.stats["role_delta"],dict(gained=31,lost=0,introduced=0,removed=19))
        self.assertEqual([self.stats["after"][k]["tp"] for k in ("action","relation","complete")],[79,152,47])
        self.assertEqual(self.stats["after_nodes"],48)
        self.assertEqual(sum(d["passed"] for d in self.stats["probes"]["after"]),17)

    def test_no_change_to_previous_panels(self):
        for name in "GH":
            _,g,rows,stats=report.evaluate(name)
            self.assertEqual(rows["before"],rows["after"])
            self.assertEqual(rows["anchored_before"],rows["anchored_after"])
            self.assertEqual(rows["admitted_before"],rows["admitted_after"])
            self.assertEqual(g,read(report.previous.OUT/(name+"-候选子图.json")))


if __name__=="__main__":
    unittest.main()
