"""Scope, temporal, evidence, projection and immutable replay checks for the role pass."""
import asyncio
from copy import deepcopy
import json
from unittest import TestCase, main, skipUnless

import caac_role_candidates as rc
import caac_role_time as clock
import caac_role_scope as sc
import caac_role_links as links
import caac_role_run as run
import caac_role_eval as evaluation


def task(text, verbs, off=0):
    target = dict(unit_id="unit",doc_version_id="version",text=text,start=off,end=off+len(text))
    job = dict(job_id="j",targets=[target],context_only=[],review=False)
    facts = []
    end = 0
    for i,word in enumerate(verbs,1):
        start = text.index(word,end)
        end = start+len(word)
        raw = dict(focus=word,kind="要求",quote=text,**{k:[] for k in run.p.LISTS})
        facts.append(dict(target="T1",job_id="j",fact_id=str(i),status="direct",unit_id="unit",
                          doc_version_id="version",fact=raw,field_support={},
                          action=dict(action_id=str(i),group_ids=["g"],focus=dict(
                              start=off+start,end=off+end,text=word))))
    return job,facts


def simulate(text, verbs, picks, off=0):
    job,facts = task(text,verbs,off)
    groups = {"g":dict(axis="actions",logic="all")}
    inv = rc.inventory(job,facts)
    raw = []
    for i,role,term in picks:
        x = text.index(term)+off
        raw.append(dict(slot=i,role=role,target="T1",start=x,end=x+len(term),text=term,pending=False))
    return sc.Scope(job,inv,facts,groups).run(raw)


class Boundaries(TestCase):
    def test_coordinate_parties(self):
        self.assertEqual(rc.pieces("企业和个人","actors"), ([(0,2),(3,5)],["和"]))

    def test_keep_modifier(self):
        self.assertFalse(rc.pieces("执行任务的企业或个人","actors")[0])

    def test_title_protection(self):
        self.assertFalse(rc.pieces("《清单及申请书》","materials")[0])

    def test_material_options(self):
        pieces,terms = rc.pieces("《通知及申请书》或者说明书","materials")
        self.assertEqual((len(pieces),terms),(2,["或者"]))

    def test_offset(self):
        j,f = task("部门应当及时归档。", ["归档"],220)
        inv = rc.inventory(j,f)
        self.assertEqual(inv["candidates"][1]["start"],224)
        rows,issues = run.parse(j,inv,json.dumps({"links":[[1,"时间",[1]]]}))
        self.assertEqual((rows[0]["text"],issues),("及时",[]))

    def test_non_unique_model_term(self):
        j,f = task("及时提交并及时归档。",["提交","归档"])
        rows,issues = run.parse(j,rc.inventory(j,f),json.dumps({"links":[["及时","时间",[1]]]}))
        self.assertEqual(rows,[])
        self.assertIn("unlocated_literal",issues[0])

    def test_bad_links(self):
        j,f=task("立即提交。",["提交"])
        inv = rc.inventory(j,f)
        for bad in ([True,"时间",[1]],[1,"执行",[True]],[1,"错误",[1]],[1,"时间",[2]],
                    [1,"时间",[]],["未出现","接收",[1]]):
            self.assertTrue(run.parse(j,inv,json.dumps({"links":[bad]}))[1])

    def test_repeated_link_rejected(self):
        j,f=task("立即提交。",["提交"])
        item=[1,"时间",[1]]
        self.assertTrue(run.parse(j,rc.inventory(j,f),json.dumps({"links":[item],"pending":[item]}))[1])

    def test_reject_cross_target(self):
        j,f=task("立即提交。",["提交"])
        j["targets"].append(task("定期检查。",["检查"])[0]["targets"][0])
        inv = rc.inventory(j,f)
        self.assertTrue(run.parse(j,inv,json.dumps({"links":[[2,"时间",[1]]]}))[1])

    def test_one_review(self):
        class Invalid(run.Session):
            async def ask(self, sid, step, body):
                return "invalid", dict(finish="stop"), "key"
        j,f=task("应当提交。",["提交"])
        rec = asyncio.run(Invalid(None,{"j":f}).extract(j,"s"))
        self.assertEqual([v["step"] for v in rec["rounds"]],["roles","review"])
        self.assertEqual(rec["state"],"invalid")
        used = asyncio.run(Invalid(None,{"j":f},reviewed={"s"}).extract(j,"s"))
        self.assertEqual([v["step"] for v in used["rounds"]],["roles"])


class Timing(TestCase):
    def test_units(self):
        for source,number,unit in (("二十日内",20,"day"),("十五个工作日内",15,"workday"),
                                   ("三十分钟内",30,"minute"),("五年",5,"year"),("提前４５日",45,"day")):
            t=clock.structured(source)
            self.assertEqual((t["value"],t["unit"]),(number,unit))

    def test_no_invented_days(self):
        for word in ("立即","定期","及时","迅速","限期"):
            self.assertNotIn("value",clock.structured(word))

    def test_range_not_reduced_to_endpoint(self):
        self.assertNotIn("value",clock.structured("三至五日"))
        self.assertNotIn("value",clock.structured("1.5小时"))

    def test_multiple_anchors(self):
        t=clock.structured("在审核通过后或批准后１０个工作日内")
        self.assertEqual((t["anchor_logic"],t["unit"],t["value"]),("any","workday",10))

    def test_calendar_date_is_not_duration(self):
        t=clock.structured("于每年8月25日前")
        self.assertEqual(t["calendar"],{"month":8,"day":25})
        self.assertNotIn("value",t)

    def test_storage(self):
        self.assertEqual(clock.structured("五年","时间","保存")["purpose"],"retention")
        self.assertEqual(clock.structured("有效期三年")["purpose"],"validity")

    def test_inner_time(self):
        rows=simulate("主管部门责令经营人限期整改。",["责令"],[(1,"时间","限期")])
        self.assertEqual((rows[0]["role"],rows[0]["host_type"]),("内层时间","embedded_action"))

    def test_material_time(self):
        rows=simulate("企业提交近三个月的记录。",["提交"],[(1,"时间","近三个月"),(1,"材料","近三个月的记录")])
        self.assertEqual(rows[0]["role"],"材料时间")
        self.assertEqual(rows[0]["host_span"],[4,11])

    def test_coverage_does_not_become_waiting_period(self):
        rows=simulate("连续两日未到的，应当核实。",["核实"],[(1,"时间","两日"),(1,"条件","连续两日未到的")])
        self.assertEqual(rows[0]["role"],"状态时间")

    def test_complete_window(self):
        rows=simulate("自申请之日起七个工作日内答复。",["答复"],[(1,"时间","七个工作日内")])
        self.assertEqual(rows[0]["text"],"自申请之日起七个工作日内")


class Scope(TestCase):
    def test_not_receiver(self):
        rows=simulate("维修人员检查设施。",["检查"],[(1,"接收","设施")])
        self.assertEqual(rows[0]["role"],"对象")

    def test_channel(self):
        rows=simulate("通过管理系统提交。",["提交"],[(1,"接收","管理系统")])
        self.assertEqual(rows[0]["role"],"渠道")

    def test_no_automatic_joint_duty(self):
        rows=simulate("会同地方机构查明。",["查明"],[(1,"接收","地方机构"),(1,"执行","地方机构")])
        self.assertEqual(rows[0]["role"],"协作")
        self.assertNotEqual(rows[1]["status"],sc.APPLY)

    def test_new_actor(self):
        rows=simulate("甲应当当日提交，另由乙核实。",["提交","核实"],
                      [(1,"执行","甲"),(2,"执行","乙"),(2,"时间","当日")])
        self.assertEqual(rows[-1]["status"],sc.HOLD)

    def test_explicit_local_recipient(self):
        rows=simulate("甲向乙报送，丙向丁报送。",["报送","报送"],
                      [(1,"执行","甲"),(2,"执行","丙"),(1,"接收","乙"),(2,"接收","丁")])
        self.assertFalse(any(r["slot"]==2 and r["text"]=="乙" for r in rows))

    def test_no_exception_copy(self):
        rows=simulate("除境外单位外，甲提交并归档。",["提交","归档"],[(1,"例外","除境外单位外")])
        self.assertEqual(len(rows),1)

    def test_tight_and_loose(self):
        t="甲应当三日内检查和清理设备，并将结果上报。"
        rows=simulate(t,["检查","清理","上报"],[(1,"时间","三日内")])
        self.assertEqual([(r["slot"],r["status"]) for r in rows],
                         [(1,sc.APPLY),(2,sc.APPLY),(3,sc.HOLD)])

    def test_cross_sentence(self):
        rows=simulate("甲向乙提交申请。丙审核。",["提交","审核"],[(2,"执行","甲")])
        self.assertEqual(rows[0]["status"],sc.HOLD)

    def test_no_spread_of_local_basis(self):
        rows=simulate("甲按照现场需要设置路标，清理杂物。",["设置","清理"],
                      [(1,"执行","甲"),(2,"执行","甲"),(1,"条件","按照现场需要")])
        self.assertEqual(len([d for d in rows if d["role"]=="条件"]),1)

@skipUnless(run.DB.is_file(),"Flash role ledger unavailable")
class Replay(TestCase):
    @classmethod
    def setUpClass(cls):
        samples=json.loads(run.flash.prior.h.PANEL.read_bytes())["samples"]
        cls.plan=[(x["job"],x["sample_id"]) for x in samples]
        cls.base=json.loads((run.prior.OUT/"关联结果.json").read_bytes())
        with run.closing(run.read_db(run.DB)) as db:
            cls.records=asyncio.run(run.Session(db,run.by_job(cls.base)).panel(cls.plan))
        cls.out=links.build(cls.plan,cls.base,cls.records)
        cls.preview=links.preview(cls.plan,cls.out)

    def test_frozen_sources(self):
        self.assertEqual(self.base,json.loads((run.prior.OUT/"关联结果.json").read_bytes()))
        for old,new in zip(self.base["facts"],self.out["facts"],strict=True):
            self.assertEqual(old["fact"]["quote"],new["fact"]["quote"])
            self.assertEqual(old.get("action",{}).get("action_id"),new.get("action",{}).get("action_id"))

    def test_tampered_position(self):
        records=deepcopy(self.records)
        records[0]["links"][0]["start"]+=1
        with self.assertRaises(ValueError):
            links.build(self.plan,self.base,records)

    def test_changed_action(self):
        base=deepcopy(self.base)
        base["facts"][0]["action"]["focus"]["start"]+=1
        with self.assertRaises(ValueError):
            links.build(self.plan,base,self.records)

    def test_all_decisions_in_source(self):
        for d in self.out["role_decisions"]:
            span=self.out["spans"][d["evidence_id"]]
            self.assertEqual((span["start_offset"],span["end_offset"],span["quote"]),
                             (d["start"],d["end"],d["text"]))

    def test_deadline_not_transferred(self):
        row=next(f for f in self.out["facts"] if f["sample_id"]=="H11" and f["fact"]["focus"]=="出具")
        self.assertEqual(row["fact"]["times"],[])
        self.assertTrue(row["fact"]["conditions"])
        self.assertTrue(any(d["fact_id"]==row["fact_id"] and d["role"]=="时间" and d["status"]==sc.HOLD
                            for d in self.out["role_decisions"]))

    def test_groups(self):
        self.assertTrue(any(g["logic"]=="any" and len(g["member_ids"])==2 for g in self.preview["role_groups"]))
        for g in self.preview["role_groups"]:
            self.assertTrue(set(g["member_ids"]) <= {d["evidence_id"] for d in self.preview["roles"]
                            if d.get("group_id")==g["group_id"]})

    def test_graph_scopes(self):
        f=next(f for f in self.out["facts"] if f["sample_id"]=="H12" and f["fact"]["focus"]=="提交")
        node=self.preview["action_nodes"][f["action"]["action_id"]]
        attrs=next(v["attributes"] for v in self.preview["graph"]["nodes"] if v["node_id"]==node)
        self.assertNotIn("timing",attrs)
        self.assertTrue(all(v["status"]==sc.APPLY for v in self.preview["roles"]))
        self.assertTrue(all(e["review_status"]=="pending" for e in self.preview["graph"]["edges"]))

    def test_copy_has_separate_recipient_role(self):
        copies = [v for v in self.preview["graph"]["edges"] if v["relation_type"]=="NOTIFIES"
                  and v["attributes"]["recipient_role"]=="copy"]
        self.assertEqual([v["attributes"]["source_term"] for v in copies],["相关单位"])

    def test_merged_evidence(self):
        self.assertEqual(sum(1 for f in self.out["facts"] if f["sample_id"]=="H03" and
                             "对告警阶段的民用航空器" in f["fact"]["conditions"]),8)
        self.assertEqual({d["text"] for d in self.out["role_decisions"]
                          if d["role"]=="协作" and d["sample_id"]=="H03"},{"接受降落的机场"})

    def test_action_scores_frozen(self):
        labels=json.loads(run.flash.prior.h.LABELS.read_bytes())
        stats,_=evaluation.metrics(self.plan,self.base,self.records,{},self.out,self.preview,labels)
        self.assertEqual(stats["before"]["all"]["scores"]["action"],stats["after"]["all"]["scores"]["action"])


if __name__=="__main__":
    main()
