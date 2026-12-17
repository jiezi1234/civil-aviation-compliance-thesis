"""Offline acceptance tests for context and provider isolation."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
import asyncio
import json
import sqlite3
import unittest

import caac_batch as b
import caac_context as ctx
import caac_context_eval as bench
import caac_flash as flash
import caac_holdout_run as prior


def window(body,start=0):
    unit="unit"
    digest=ctx.p.sha(body.encode())
    row=dict(unit_id=unit,doc_version_id="doc",body_sha256=digest,body_text=body,
             url="https://example.invalid",path="fixture",file_sha256=digest,page_start=None)
    seg=dict(row,start=start,end=len(body),text=body[start:],title="示例规定")
    return ctx.Window(ctx.ev.Index({unit:row}),seg,"job","test","T1")


def check_actor(t,action,name):
    w=window(t)
    a=t.rindex(action)
    opts,rule,safe,partners=w.actor_options(a,a+len(action),w.scope(a),{"actors":[name]})
    return ([t[slice(*x)] for x in opts],rule,safe,[t[slice(*x)] for x in partners])


def quotes(w):
    def val(key):
        return w.index.spans[key]["quote"] if key else None
    return [(val(d["mention_id"]),val(d["source_id"])) for d in w.scan()]


class Rules(unittest.TestCase):
    def test_sibling_reset(self):
        t="管理局应当：\n（一）由项目法人提出申请；\n（二）审核申请。"
        self.assertEqual(check_actor(t,"提出","管理局")[0],["项目法人"])
        self.assertEqual(check_actor(t,"审核","管理局")[:3],(["管理局"],"governing_list",True))

    def test_procedure_does_not_give_a_subject(self):
        t="管理局应当履行以下程序：\n（一）提出申请。"
        self.assertFalse(check_actor(t,"提出","管理局")[2])

    def test_receiver_is_not_agent(self):
        t="管理局应当：（一）立即向相关单位发出通知。"
        self.assertEqual(check_actor(t,"发出","管理局")[:3],(["管理局"],"governing_list",True))

    def test_no_transfer_across_subject_or_nested_command(self):
        for text in ("甲方应当：\n（一）乙方立即提交。","甲方应当：\n（一）要求乙方提交。",
                     "甲方应当：\n（一）改由乙方提交。","甲方、乙方应当：\n（一）分别提交。",
                     "甲方应当：\n（一）委托乙方提交。","甲方应当：\n（三）提交。"):
            with self.subTest(text=text):
                options,rule,safe,_=check_actor(text,"提交","甲方")
                self.assertFalse(safe and "甲方" in options)

    def test_no_cross_item(self):
        t="履行程序：\n（一）甲方应当申请；\n（二）签发。"
        self.assertFalse(check_actor(t,"签发","甲方")[2])

    def test_penalty_needs_review(self):
        t="由管理部门责令改正；逾期未改正的，处以罚款。"
        self.assertFalse(check_actor(t,"处以","管理部门")[2])

    def test_separate_participant(self):
        t="管理局应当：\n（一）会同登记机关，立即查明情况。"
        options,rule,safe,partners=check_actor(t,"查明","管理局")
        self.assertEqual((options,safe,partners),(["管理局"],True,["登记机关"]))

    def test_two_aliases_without_model_fact(self):
        w=window("包括甲公司（以下简称甲）和乙公司（以下简称乙）。")
        self.assertEqual(quotes(w),[("甲","甲公司"),("乙","乙公司")])

    def test_competing_antecedents(self):
        w=window("使用甲系统和乙系统，该系统正常运行。")
        self.assertEqual(quotes(w),[("该系统",None)])
        self.assertEqual(len(w.refs[0]["candidates"]),2)

    def test_new_branch_and_external_window(self):
        w=window("（一）使用甲系统；\n（二）该系统正常运行。")
        self.assertEqual(quotes(w),[("该系统",None)])
        text="使用甲系统。该系统正常运行。"
        w=window(text,text.index("该系统"))
        self.assertEqual(quotes(w),[("该系统",None)])
        with self.assertRaises(ValueError):
            w.sid((-2,1))

    def test_possessive_and_channel(self):
        w=window("由承运人通过其所在单位申报。")
        self.assertEqual(quotes(w),[("其","承运人")])

    def test_review_limits_and_scope(self):
        w=window("使用甲系统和乙系统，该系统正常运行。")
        w.scan()
        job={"job_id":"job","targets":[w.seg]}
        rec={"rounds":[],"state":"success"}
        args=(job,rec,w.refs,[],w.index.spans)
        messages=ctx.review_messages(*args)
        self.assertIn('"options"',messages[1]["content"])
        self.assertEqual(ctx.validate_review(messages,'{"answers":[[1]]}')[0]["review_status"],"pending")
        for raw in ('{"answers":[[2]]}','{"answers":[[true]]}','{"answers":[[0,1]]}',
                    '{"answers":[["甲系统"]]}','{"answers":[]}'):
            with self.assertRaises(ValueError):
                ctx.validate_review(messages,raw)
        rec["rounds"].append({"step":"review"})
        self.assertIsNone(ctx.review_messages(*args))
        rec["rounds"].clear()
        w.index.spans[w.refs[0]["candidates"][0]]["unit_id"]="other"
        with self.assertRaises(ValueError):
            ctx.review_messages(*args)

    def test_cost_and_model(self):
        self.assertEqual(flash.cost(1000000,1000000),10*flash.SCALE)
        self.assertEqual(flash.cost(1000000,0,1000000),4000000)
        with self.assertRaises(ValueError):
            flash.cost(5,0,6)
        self.assertEqual(flash.OPTIONS["thinking"],{"type":"disabled"})
        self.assertNotEqual(flash.MODEL,b.MODEL)
        self.assertNotIn("enable_thinking",flash.payload([]))

    def test_flash_stop_and_resume(self):
        class Deny:
            async def post(self,*a,**kw):
                raise AssertionError("Unexpected transport")
        with closing(flash.ledger(":memory:")) as db:
            db.execute("INSERT INTO calls(id,sample,step,state,start,reserved,spent) "
                       "VALUES('p','old','old','unknown',0,?,0)",(flash.LIMIT,))
            sess=flash.Session(db,Deny(),"fake")
            with self.assertRaisesRegex(flash.Stopped,"budget"):
                asyncio.run(sess.ask("unit","split",flash.payload([])))

    def test_failed_or_reflected_call_keeps_reservation(self):
        class Echo:
            async def post(self,*a,**kw):
                class Result:
                    status_code=200
                    content=b"do-not-log"
                return Result()
        with closing(flash.ledger(":memory:")) as db:
            for _ in range(2):
                session=flash.Session(db,Echo(),"do-not-log")
                with self.assertRaisesRegex(flash.Stopped,"unknown"):
                    asyncio.run(session.ask("unit","direct",flash.payload([])))
            self.assertEqual(db.execute("SELECT count(*) FROM calls").fetchone()[0],1)
            self.assertGreater(flash.totals(db)[1],0)
            self.assertIsNone(db.execute("SELECT reply FROM calls").fetchone()[0])


class Regression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan,cls.labels=prior.frozen()
        with closing(sqlite3.connect(prior.DB.as_uri()+"?mode=ro",uri=True)) as db:
            cls.qwen,_=prior.replay(db,cls.plan)
        cls.a=bench.build(cls.plan,cls.qwen)

    def test_ten_pairs_and_unlabeled_references(self):
        _,_,_,spans,refs,_=self.a
        result=bench.context_scores(refs,spans,self.labels)
        self.assertEqual(result["scores"]["tp"],10)
        self.assertEqual(result["scores"]["fp"],0)
        self.assertEqual(result["states"].get("candidate"),1)
        self.assertEqual(result["states"].get("unresolved"),1)

    def test_raw_preserved_and_pending(self):
        source,pre,new,spans,refs,decisions=self.a
        self.assertEqual([f["fact"] for f in source],[f["fact"] for f in new])
        self.assertEqual(sum(f["status"]=="hold" for f in source),10)
        self.assertTrue(all(f["review_status"]=="pending" for f in new+refs+decisions))
        for f in new:
            for k in f["evidence_ids"]:
                self.assertEqual(f["unit_id"],spans[k]["unit_id"])
            for item in f["field_support"].values():
                self.assertTrue(set(item["evidence_ids"])<=set(f["evidence_ids"]))
        unaligned=next(f for f in new if f["sample_id"]=="H04" and f["fact"]["kind"]=="定义")
        self.assertEqual(unaligned["status"],"hold")
        self.assertFalse(unaligned["evidence_ids"])

    def test_correctly_anchored_actors(self):
        old,_,new,spans,_,_=self.a
        for f in new:
            if f["sample_id"]=="H03":
                self.assertEqual(f["field_support"]["actors[0]"]["mode"],"governing_list")
            if f["sample_id"]=="H10" and f["fact"]["focus"]=="颁发":
                self.assertEqual(f["status"],"multi")
                self.assertFalse(f["fact"]["times"])
        result,_=bench.stats(self.labels,new,spans)
        self.assertEqual(result["all"]["scores"]["actors"]["tp"],38)
        self.assertEqual(result["all"]["scores"]["action"]["tp"],51)
        self.assertEqual(next(f for f in new if f["sample_id"]=="H02")["status"],"hold")

    def test_tampering_rejected(self):
        source,spans,*_=self.a
        other=deepcopy(source[0])
        other["sample_id"]="another"
        with self.assertRaises(ValueError):
            ctx.resolve(self.plan,[other],spans)
        altered=deepcopy(spans)
        altered[source[0]["evidence_ids"][0]]["quote"]="tampered"
        with self.assertRaises(ValueError):
            ctx.resolve(self.plan,source,altered)

    def test_dev_guards(self):
        a=bench.build(b.load_plan(),bench.audit.read("任务记录.json"))
        old,_,new,spans,refs,_=a
        self.assertEqual([f["status"] for f in old],[f["status"] for f in new])
        self.assertEqual(Counter(f["status"] for f in new),dict(direct=92,multi=7,hold=2,quarantine=1))
        system=[spans[r["source_id"]]["quote"] for r in refs if r["sample_id"]=="D43"]
        self.assertEqual(system,["中国民用航空安全信息系统"]*2)
        self.assertTrue(all(not f["evidence_ids"] for f in new if f["status"]=="quarantine"))

    @unittest.skipUnless(flash.DB.exists(),"No Flash trial")
    def test_frozen_flash_replay(self):
        with closing(sqlite3.connect(flash.DB.as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory=sqlite3.Row
            recs=asyncio.run(flash.Session(db).panel(self.plan))
            self.assertTrue(all(r["state"]=="success" for r in recs))
            self.assertTrue(all(sum(t["step"]=="review" for t in r["rounds"])<=1 for r in recs))
            self.assertLessEqual(sum(flash.totals(db)),flash.LIMIT)
        src,_,new,spans,refs,decisions=bench.build(self.plan,recs)
        self.assertEqual([r["fact"] for r in src],[r["fact"] for r in new])
        by_id={f["fact_id"]:f for f in new}
        proposals=[d for d in decisions if d["role"]=="proposed_actor"]
        self.assertTrue(any(d["status"]=="candidate" for d in proposals))
        self.assertTrue(all(not by_id[d["fact_id"]]["fact"]["actors"] for d in proposals))
        self.assertEqual(bench.context_scores(refs,spans,self.labels)["scores"]["tp"],10)
        self.assertEqual(bench.review_plan(self.plan,recs,refs,decisions,spans),{})


if __name__=="__main__":
    unittest.main()
