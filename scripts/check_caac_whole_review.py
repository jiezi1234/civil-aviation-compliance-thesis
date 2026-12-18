"""Adversarial review failures, provider separation, and budget invariants. No real HTTP requests."""
import asyncio
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import unittest

import httpx
import caac_whole_firewall as guard
import caac_whole_focus as focus
import caac_whole_inspect as inspect
import caac_whole_review as rv
import caac_whole_run as run
import caac_whole_stress as stress
import caac_whole_tasks as task
import caac_whole_transfer as transfer
from caac_whole_tasks import sg, ctx


class IndependentRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases=ctx.read(ctx.CONTEXT)["cases"]
        cls.raw=ctx.read(task.RAW)
        cls.pairs=ctx.read(focus.PAIRS)
        cls.questions=ctx.read(run.PROBES)
        cls.report=ctx.read(rv.AUDIT)

    def test_different_provider_same_input(self):
        jobs=task.plan(self.cases)
        for s in self.cases:
            a,b=(x for x in jobs if x["sid"]==s and x["step"]!="alone")
            self.assertNotEqual(a["provider"],b["provider"])
            self.assertEqual(a["body"]["messages"][1],b["body"]["messages"][1])
            self.assertNotEqual(a["body"]["messages"][0],b["body"]["messages"][0])

    def test_review_no_hidden_answers(self):
        jobs=inspect.plan(self.cases,self.raw,self.questions)
        for j in jobs:
            x=json.loads(j["body"]["messages"][1]["content"])
            for item in x["待核条目"]:
                self.assertTrue(set(item) in ({"id","问题","答复"},{"id","规则"}))
                self.assertNotIn("expected",sg.pack(item))

    def test_flip_labels_keeps_requests(self):
        changed=deepcopy(self.questions)
        for qs in changed.values():
            for p in qs.values():
                p["expected"]="x"
                p["anchor"]="y"
        self.assertEqual(inspect.plan(self.cases,self.raw,self.questions),inspect.plan(self.cases,self.raw,changed))

    def test_blind_outputs_never_in_review(self):
        raw=deepcopy(self.raw)
        raw["replies"]["blind"]["Q01"]["text"]="unrelated"
        self.assertEqual(inspect.plan(self.cases,self.raw,self.questions),inspect.plan(self.cases,raw,self.questions))

    def test_pairs_isolated(self):
        jobs,assign=focus.plan(self.cases,self.raw,self.questions,self.pairs)
        self.assertEqual(len(jobs),58)
        self.assertEqual(sum(map(len,assign.values())),218)
        for sid in self.cases:
            a,b=[set(assign[sid+"/"+part]) for part in "AB"]
            self.assertFalse(a&b)
            self.assertEqual({k for k in a|b if k.startswith("contrast/")},{"contrast/0","contrast/1"})
            self.assertEqual(len([k for k in a if k.startswith("contrast/")]),1)

    def test_source_for_review_is_target(self):
        jobs,_=focus.plan(self.cases,self.raw,self.questions,self.pairs)
        for job in jobs:
            data=json.loads(job["body"]["messages"][1]["content"])
            self.assertEqual(set(data),{"T","题目"})
            self.assertEqual(data["T"],self.cases[job["sid"].split("/")[0]]["T"]["span"][2])
            self.assertTrue(all(set(q)=={"id","问题","说法"} for q in data["题目"]))

    def test_abstain_on_bad_id(self):
        row=dict(id=1,v="支持",q="国家保密规定",why="可定位")
        for bad in (True, "1", 1.0, None, ["a"]):
            result,extra=self.sample([dict(row,id=bad)])
            self.assertIn("missing",result["K"]["errors"])
            self.assertTrue(extra)

    def sample(self,items):
        return rv.ballots(self.cases["Q01"],dict(id="r",usage={"finish":"stop"},text=sg.pack(dict(checks=items))),
                          {1:"K"})

    def test_duplicate_id_never_last_wins(self):
        r=dict(id=1,v="支持",q="国家保密规定",why="成立")
        result,_=self.sample([r,dict(r,v="反驳")])
        self.assertFalse(result["K"]["usable"])
        self.assertEqual(result["K"]["errors"],["duplicate_id"])

    def test_unanchored_reason(self):
        for q in ("无此规定。","国家保密规定！","国家 保密规定","",None):
            row,_=self.sample([dict(id=1,q=q,v="支持",why="同意")])
            self.assertFalse(row["K"]["usable"])

    def test_invalid_verdict(self):
        for v in ("正确",None,[],1,"已审核"):
            rows,_=self.sample([dict(id=1,q="国家保密规定",v=v,why="同意")])
            self.assertFalse(rows["K"]["usable"])

    def test_invalid_secondary_quote(self):
        row=dict(id=1,q="国家保密规定",v="支持",why="同意",extra=[["X1","其他"]])
        result,_=self.sample([row])
        self.assertFalse(result["K"]["usable"])

    def test_missing_reason(self):
        result,_=self.sample([dict(id=1,q="国家保密规定",v="支持",why=" ")])
        self.assertFalse(result["K"]["usable"])

    def test_initial_totals(self):
        s=self.report["tests"]["initial"]["stats"]
        self.assertEqual((s["total"],s["exact"],s["risk_found"],s["accepted"]),(51,39,29,16))
        self.assertEqual(s["accepted"]+s["false_alarm"]+2,s["acceptable"])

    def test_paired_results(self):
        q=self.report["tests"]["contrasts"]["stats"]
        self.assertEqual((q["total"],q["pair_both_correct"],q["false_accept"]),(58,19,4))

    def test_fallback_can_only_defer(self):
        checks=guard.build(self.cases,self.report)
        for key,d in checks["results"].items():
            for r in d["rows"]:
                self.assertTrue(r["before"]==r["after"] or r["after"]=="回查")
        z=checks["results"]["contrasts"]["stats"]
        self.assertEqual((z["before_missed"],z["after_missed"],z["after_inconclusive"]),(4,0,10))
        self.assertEqual(checks["results"]["repeated"]["stats"]["after_kept"],13)

    def test_stress(self):
        report=stress.run()
        self.assertEqual(report["total"],116)
        self.assertEqual(report["matched"],116)
        self.assertEqual(report["missed_bad"],0)


class Journal(unittest.TestCase):
    def setUp(self):
        self.db=run.flash.ledger(":memory:")
        self.addCleanup(self.db.close)
        self.job=task.request("EXAMPLE","whole","JSON",{"T":"登记"} ,500)

    def reply(self, status, payload=None, raw=None):
        return httpx.Response(status,json=payload,content=raw) if raw is None else httpx.Response(status,content=raw)

    def fake(self, response, now=0):
        class Fake:
            async def post(inner, url, json, headers):
                self.assertEqual(url,task.URLS["deepseek"])
                if isinstance(response,Exception):
                    raise response
                return response
        return asyncio.run(run.execute(self.db,self.job,Fake(),"private-test-value",now))

    def output(self):
        return dict(choices=[dict(finish_reason="stop",message=dict(content='{"rules":[]}'))],
                    usage=dict(prompt_tokens=27,completion_tokens=15,prompt_cache_hit_tokens=10),
                    model="deepseek-flash",id="example")

    def row(self):
        return self.db.execute("SELECT * FROM calls").fetchone()

    def test_fee_uses_shared_scale(self):
        self.assertEqual(task.fee("deepseek",100,50,2),200*98+4*2+800*50)
        self.assertEqual(task.fee("qwen",100,50),100*80+50*200)
        self.assertEqual(task.CAP*2,task.SCALE)

    def test_invalid_usage(self):
        for p,m,n,k in (("deepseek",True,2,0),("deepseek",10,8,12),("qwen",32001,50,0),
                       ("test",10,8,1),("deepseek",20,-1,1)):
            with self.assertRaises(ValueError):
                task.fee(p,m,n,k)

    def test_known_journal(self):
        self.fake(self.reply(200,self.output()))
        self.assertEqual(len(run.verified(self.db,[self.job])),1)
        self.assertEqual(self.row()["spent"],task.fee("deepseek",27,15,10))
        self.assertEqual(self.row()["reserved"],0)

    def test_cache_no_repeat_dispatch(self):
        self.fake(self.reply(200,self.output()))
        asyncio.run(run.live(self.db,[self.job],[]))
        self.assertEqual(self.db.execute("SELECT count(*) FROM calls").fetchone()[0],1)

    def test_do_not_retry_unknown(self):
        with self.assertRaises(run.flash.Stopped):
            self.fake(httpx.ReadTimeout("test"))
        self.assertEqual(self.row()["reserved"],task.reserve(self.job))
        self.assertEqual(self.row()["state"],"unknown")
        with self.assertRaises(sg.Invalid):
            asyncio.run(run.live(self.db,[self.job],[]))

    def test_4xx_stops(self):
        with self.assertRaises(run.flash.Stopped):
            self.fake(self.reply(429,{}))
        self.assertEqual(self.row()["reserved"],0)
        self.assertEqual(self.row()["state"],"http_429")

    def test_5xx_holds(self):
        with self.assertRaises(run.flash.Stopped):
            self.fake(self.reply(502,{}))
        self.assertGreater(self.row()["reserved"],0)

    def test_reflected_secret_not_cached(self):
        payload=self.output()
        payload["id"]="private-test-value"
        with self.assertRaises(run.flash.Stopped):
            self.fake(self.reply(200,payload))
        self.assertIsNone(self.row()["reply"])
        self.assertIsNone(self.row()["response_id"])

    def test_wrong_model(self):
        with self.assertRaises(run.flash.Stopped):
            self.fake(self.reply(200,dict(self.output(),model="other")))
        self.assertFalse(self.row()["usage"])

    def test_ledger_overflow(self):
        self.db.execute("INSERT INTO calls(id,state,spent,reserved) VALUES ('x','success',?,0)",(task.CAP-1,))
        with self.assertRaises(run.flash.Stopped):
            run.allowance(self.db,self.job,0)

    def test_reservation_throttles_next(self):
        self.db.execute("INSERT INTO calls(id,state,spent,reserved) VALUES ('x','sending',0,?)",(task.CAP,))
        self.assertGreater(run.allowance(self.db,self.job,0),0)

    def test_tamper_cached_spend(self):
        self.fake(self.reply(200,self.output()))
        self.db.execute("UPDATE calls SET spent=0")
        with self.assertRaises(sg.Invalid):
            run.verified(self.db,[self.job])

    def test_ledger_orphan(self):
        self.fake(self.reply(200,self.output()))
        with self.assertRaises(sg.Invalid):
            run.verified(self.db,[])

    def test_request_change(self):
        self.fake(self.reply(200,self.output()))
        other=task.request("EXAMPLE","whole","JSON",{"T":"改变"},500)
        with self.assertRaises(sg.Invalid):
            run.verified(self.db,[other])

    def test_ledger_chain(self):
        with closing(sg.readonly(transfer.JOURNAL)) as db:
            n,paid,held=db.execute("SELECT count(*),sum(spent),sum(reserved) FROM calls").fetchone()
        self.assertEqual((n,paid,held),(223,44401352,0))
        self.assertLess(paid,task.CAP)


if __name__=="__main__":
    unittest.main()
