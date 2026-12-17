"""Offline positive and negative tests for within-target sharing, group logic and provenance."""
from copy import deepcopy
from unittest import TestCase,main
from unittest.mock import patch

import caac_condition_groups as groups
import caac_shared_scope as engine
import caac_scope_eval as evaluate


def segment(text,off=17):
    return dict(start=off,end=off+len(text),text=text)


def heading(txt):
    return next(groups.headings(segment(txt)))


def term(s,text):
    start=s["text"].index(text)
    return groups.sc.evidence(s,start,start+len(text))


class Conditions(TestCase):
    def test_full_item_and_number_offsets(self):
        h=heading("有下列情形之一的，应当报告：\n（一）起飞，遇险的；\n（二）跑道或者滑行道关闭的。")
        self.assertEqual(h["logic"],"any")
        self.assertEqual([r["term"]["text"] for r in h["items"]],["起飞，遇险的","跑道或者滑行道关闭的"])
        self.assertEqual(h["items"][0]["number"]["start"],h["stop"]+2)

    def test_all_and_number_variants(self):
        for a,b in [("(1)","(2)"),("（１）","（２）"),("(a)","(b)"),("（一）","（二）")]:
            for cue in ["同时符合以下条件","具备下列全部条件","同时满足以下两项条件"]:
                self.assertEqual(heading(cue+"的，应当受理："+a+"证件有效；"+b+"资料齐全。")["logic"],"all")

    def test_incomplete(self):
        for body in ("（一）甲；（三）乙。","（一）甲；（一）乙。","（一）甲；（二）乙","（一）甲。",
                     "(a)甲；(2)乙。","(a)甲；(b)甲。","（一）甲；（二）。","（一）甲（二）乙。",
                     "(a)甲；(b)乙。(c)丙。","(1)甲：(a)乙；(b)丙；(2)丁。"):
            with self.subTest(body=body):
                self.assertEqual(heading("有下列情形之一的，应当处置："+body)["logic"],"unresolved")

    def test_no_guessing_operator(self):
        for cue in ("具备下列条件","同时符合下列条件之一","不具备下列全部条件","有下列三项情形之一",
                    "有下列情形之一的，但不包括例外情形","有下列情形之一的，应当履行下列职责"):
            self.assertEqual(heading(cue+"：(1)资料齐全；(2)签名。")["logic"],"unresolved")

    def test_duties_are_not_triggers(self):
        self.assertFalse(list(groups.headings(segment("申请人应当履行下列职责：(1)签名；(2)核对。"))))

    def test_fine_ceiling_not_a_new_list(self):
        h=heading("有下列情形之一的，处一万元以上五万元以下罚款：（一）未登记的；（二）不提供资料的。")
        self.assertEqual(h["logic"],"any")
        h=heading("有下列情形之一的，应当履行以下义务：（一）报告；（二）登记。")
        self.assertEqual(h["logic"],"unresolved")

    def test_inline_party_prefix(self):
        s=segment("甲公司、乙公司未提交资料的，或者不接受检查的，予以警告。")
        _,items,cues=groups.inline(s,[term(s,x) for x in ("甲公司、乙公司未提交资料的","或者不接受检查的")],
                                 [term(s,x) for x in ("甲公司","乙公司")])
        self.assertEqual([i["text"] for i in items],["未提交资料的","不接受检查的"])
        self.assertEqual(cues[0]["text"],"，或者")

    def test_longer_choice(self):
        parts=["未报告的","或未提交资料的","或不接受检查的"]
        s=segment("，".join(parts)+"，应当处理。")
        all_terms=[term(s,x) for x in parts]
        self.assertIsNone(groups.inline(s,all_terms[:2],[]))
        item=groups.inline(s,all_terms,[])
        self.assertEqual([x["text"] for x in item[1]],["未报告的","未提交资料的","不接受检查的"])

    def test_not_a_choice(self):
        for sep in ["，并且","，或者另由","。或","；或","，但","，"]:
            s=segment("未提交资料的"+sep+"不接受检查的，予以警告。")
            self.assertIsNone(groups.inline(s,[term(s,"未提交资料的"),term(s,"不接受检查的")],[]))

    def test_reference(self):
        self.assertTrue(engine.local_subject("记录。应当及时","上述材料。"))
        self.assertTrue(engine.local_subject("记录.必须","其中最早的项目。"))

    def test_sharing_stops(self):
        for gap in ("。监管单位应当","。另由甲公司","；应当","。应当先审核。应当","。\n应当",
                    "。但是，必须","，乙公司负责复核。应当","。若申请人到场，应当","。委托其他人"):
            self.assertFalse(engine.local_subject(gap,"其中的规定。"))
        self.assertFalse(engine.local_subject("。应当","所有业务。"))


def plan_for(path):
    return [(s["job"],s["sample_id"]) for s in evaluate.prev.read(path)["samples"]]


def find(bundle,sid,word):
    return next(f for f in bundle["facts"] if f["sample_id"]==sid and f.get("action")
                and engine.head(f)["text"]==word)


def synthetic(text):
    """Build a complete in-memory source, with no references to a real label or existing graph."""
    job,sid=deepcopy(next(p for p in plan_for(evaluate.v.PANEL) if p[1]=="G15"))
    plan=[(job,sid)]
    t=job["targets"][0]
    row=dict(engine.prev.actions.source_rows(plan)[t["unit_id"]])
    digest=evaluate.v.p.sha(text.encode())
    row.update(body_text=text,body_sha256=digest)
    t.update(text=text,start=0,end=len(text),body_sha256=digest)
    src={t["unit_id"]:row}
    idx=engine.ev.Index(src)
    primary=idx.add(t,(0,len(text)))
    act=term(t,"受理")
    a=dict(action_id="demo",focus=act,action_text="受理",action_code=None,modal=term(t,"应当"),
           group_ids=[],threshold=None,warnings=[])
    raw=dict(kind="要求",focus="受理",quote=text,source_span=dict(
        start=0,end=len(text),unit_id=t["unit_id"],body_sha256=digest),**{k:[] for k in engine.prev.p.LISTS})
    f=dict(action=a,sample_id=sid,job_id=job["job_id"],fact_id="item",unit_id=t["unit_id"],target="T1",
           doc_version_id=t["doc_version_id"],fact=raw,review_status="pending",status="direct",remaining=[],
           evidence_ids=[primary],support_roles=dict(primary=[primary]),field_support={},links=[],role_ids=[])
    bundle=dict(version=engine.prev.VERSION,facts=[f],groups={},role_groups=[],role_decisions=[],spans=idx.spans)
    with patch.object(engine.prev.actions,"source_rows",return_value=src):
        result=engine.normalize(plan,bundle)
        graph=engine.preview(plan,result)
    return result,graph


class Projection(TestCase):
    def test_all_in_graph(self):
        b,p=synthetic("同时具备下列条件的，主管单位应当受理：\n(1)已登记；(2)证件有效。")
        evaluate.verify(b,p)
        self.assertEqual(set(p["action_nodes"]),{"demo"})
        self.assertEqual([e["attributes"]["logic_path"][0] for e in p["graph"]["edges"]
                          if e["relation_type"]=="REQUIRES_CONDITION"],["all","all"])

    def test_missing_member_or_ambiguous_operator(self):
        for txt in ["同时满足以下条件的，应当受理：(1)已登记；(3)证件有效。",
                    "具备下列条件的，应当受理：(1)已登记；(2)证件有效。"]:
            b,p=synthetic(txt)
            self.assertFalse(p["action_nodes"])
            self.assertIn("uncertain_condition_group",b["facts"][0]["remaining"])


class Replay(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan=plan_for(evaluate.v.PANEL)
        cls.original=evaluate.read("G-事件证据")
        cls.g=engine.normalize(cls.plan,cls.original)
        cls.pg=engine.preview(cls.plan,cls.g)
        hp=plan_for(evaluate.v.h.PANEL)
        cls.h=engine.normalize(hp,evaluate.read("H-事件证据"))
        cls.ph=engine.preview(hp,cls.h)

    def test_source_and_integrity(self):
        self.assertEqual(self.original,evaluate.read("G-事件证据"))
        self.assertEqual(engine.normalize(self.plan,self.original),self.g)
        evaluate.verify(self.g,self.pg)
        evaluate.verify(self.h,self.ph)

    def test_version_guard(self):
        with self.assertRaises(ValueError):
            engine.normalize(self.plan,self.g)

    def test_foreign_evidence(self):
        other=deepcopy(self.original)
        find(other,"G15","组织修改")["unit_id"]="foreign"
        with self.assertRaises(ValueError):
            engine.normalize(self.plan,other)

    def test_changed_target(self):
        bad=deepcopy(self.plan)
        bad[0][0]["targets"][0]["text"]+="。"
        with self.assertRaises(ValueError):
            engine.normalize(bad,self.original)

    def test_changed_role(self):
        bad=deepcopy(self.original)
        next(d for d in bad["role_decisions"] if d["sample_id"]=="G07")["text"]="错误位置"
        with self.assertRaises(ValueError):
            engine.normalize(self.plan,bad)

    def test_sole_group_hold_resolved(self):
        f=find(self.g,"G15","组织修改")
        self.assertEqual(f["resolved_scope_warnings"],["partial_condition_group"])
        self.assertEqual(f["review_status"],"pending")
        self.assertIn(engine.aid(f),self.pg["action_nodes"])
        g=self.g["groups"][f["action"]["group_ids"][0]]
        self.assertEqual(g["logic"],"any")
        self.assertEqual(len(g["number_evidence"]),5)
        self.assertEqual([item["text"] for item in g["alternatives"]],f["fact"]["conditions"])
        self.assertIn("，",f["fact"]["conditions"][2])

    def test_other_blocker_survives(self):
        other=deepcopy(self.original)
        find(other,"G15","组织修改")["remaining"].append("other_problem")
        revised=engine.normalize(self.plan,other)
        f=find(revised,"G15","组织修改")
        self.assertEqual(f["status"],"hold")
        self.assertNotIn(engine.aid(f),engine.preview(self.plan,revised)["action_nodes"])

    def test_old_list_disagreement_cannot_release(self):
        other=deepcopy(self.original)
        gid=find(other,"G15","组织修改")["action"]["group_ids"][0]
        other["groups"][gid]["alternatives"].pop()
        revised=engine.normalize(self.plan,other)
        f=find(revised,"G15","组织修改")
        self.assertIn("uncertain_condition_group",f["remaining"])
        self.assertNotIn(engine.aid(f),engine.preview(self.plan,revised)["action_nodes"])

    def test_all_three_older_members(self):
        f=find(self.h,"H15","报告")
        self.assertEqual(len(f["fact"]["conditions"]),3)
        self.assertIn(engine.aid(f),self.ph["action_nodes"])

    def test_sanction_branches(self):
        warn=find(self.g,"G06","警告")
        fine=find(self.g,"G06","处以")
        self.assertFalse(warn["fact"]["materials"])
        self.assertEqual(set(fine["fact"]["conditions"])-set(warn["fact"]["conditions"]),{"情节严重的"})
        self.assertNotIn("情节严重的",warn["fact"]["conditions"])
        for f,n in [(warn,2),(fine,3)]:
            p=self.g["condition_formulas"][engine.aid(f)]
            self.assertEqual((p["logic"],len(p["parts"])),("all",n))
            self.assertEqual(p["parts"][-1]["logic"],"any")
            self.assertEqual(len(p["parts"][-1]["members"]),2)
            self.assertEqual(f["fact"]["recipients"],["机场管理机构","驻场民航单位"])
            self.assertFalse(f["fact"]["actors"])
        self.assertIn(engine.aid(warn),self.pg["action_nodes"])
        self.assertNotIn(engine.aid(fine),self.pg["action_nodes"])

    def test_real_heading_not_title(self):
        for word in ("行使","确保","配合"):
            f=find(self.g,"G07",word)
            self.assertEqual(f["fact"]["actors"],["委任代表"])
            self.assertEqual(f["field_support"]["actors[0]"]["mode"],"role_scope")
        self.assertFalse(find(self.g,"G07","确保")["fact"]["conditions"])
        self.assertEqual(find(self.g,"G07","配合")["fact"]["conditions"],["在民航行政机关对其进行监管时"])

    def test_unique_antecedent_only(self):
        d=find(self.g,"G22","使用")["fact"]
        self.assertEqual(d["actors"],["管制单位"])
        self.assertFalse(d["conditions"])
        self.assertEqual(find(self.g,"G22","合并")["fact"]["conditions"],["引导航空器飞行的需要"])
        source=deepcopy(self.original)
        actor=next(x for x in source["role_decisions"] if x["sample_id"]=="G22" and x["role"]=="执行")
        actor["origin"]="shared"
        self.assertFalse(find(engine.normalize(self.plan,source),"G22","使用")["fact"]["actors"])

    def test_object_and_scope(self):
        for word in ("接受","飞行"):
            f=find(self.g,"G21",word)
            self.assertFalse(f["fact"]["actors"])
            self.assertEqual(f["fact"]["conditions"],["在此空域内飞行的航空器"])
            self.assertNotIn(engine.aid(f),self.pg["action_nodes"])
        self.assertEqual(find(self.g,"G19","偏离")["fact"]["conditions"],["在中华人民共和国境内"])

    def test_unverified_material_is_not_erased(self):
        other=deepcopy(self.original)
        find(other,"G21","飞行")["fact"]["materials"]=["未核清材料"]
        f=find(engine.normalize(self.plan,other),"G21","飞行")
        self.assertEqual(f["fact"]["materials"],["未核清材料"])
        self.assertEqual(f["status"],"hold")

    def test_adjacent_notification(self):
        notice=find(self.h,"H14","通知")["fact"]
        publish=find(self.h,"H14","发布")["fact"]
        self.assertEqual(notice["conditions"],publish["conditions"])
        self.assertEqual(publish["actors"],["空中交通管理部门"])
        self.assertNotEqual(notice["actors"],publish["actors"])
        self.assertNotIn(notice["conditions"][0],find(self.h,"H14","报")["fact"]["conditions"])

    def test_deadline(self):
        f=next(f for f in self.g["facts"] if f["sample_id"]=="G18" and "在评标结果公示后" in f["fact"]["conditions"])
        self.assertEqual(f["fact"]["times"],["在投标有效期结束日三十个工作日前"])

    def test_request_and_enforcement(self):
        self.assertEqual(find(self.g,"G13","提供")["fact"]["recipients"],["旅客"])
        self.assertTrue(any(d["rule"]=="enforcement" and d["term"]["text"]=="地区管理局"
                            for d in self.h["scope_changes"] if d["sample_id"]=="H09"))

    def test_stable_predictions(self):
        for name,b,path in [("G",self.g,evaluate.v.LABELS),("H",self.h,evaluate.v.h.LABELS)]:
            labels=evaluate.prev.read(path)
            prior=evaluate.read(name+"-评分差异")["after"]
            result=evaluate.score.evaluate(labels,b)
            delta=evaluate.prev.changes(prior,result)
            self.assertEqual((delta["introduced"],delta["lost"]),(0,0))
            self.assertGreaterEqual(delta["gained"],24 if name=="G" else 3)
            self.assertEqual(evaluate.score.summary(result)["action"],evaluate.score.summary(prior)["action"])


if __name__=="__main__":
    main()
