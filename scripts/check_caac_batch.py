"""Exercise the run ledger and all network branches offline."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
import httpx

import caac_batch as b
import caac_batch_audit as audit


class Checks(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.path = Path(self.root.name)/"run.db"
        self.db = b.ledger(self.path)
        self.addCleanup(self.db.close)
        self.plan = b.load_plan()
        self.job = next(j for j,s in self.plan if s == "D32")
        self.anchor = dict(target="T1",kind="要求",focus="作出",quote=self.job["targets"][0]["text"])
        self.fact = dict(self.anchor, actors=["民航局"],materials=[],recipients=[],conditions=[],
                         exceptions=[],times=[],qualifiers=[],uncertain="")
        self.now = 1000.0
        self.sent = []

    def reply(self, fact=None, finish="stop"):
        return dict(state="success",usage=dict(input=600,output=160,finish=finish),
                    reply=b.encode(dict(facts=[fact or self.fact])))

    def runner(self,*results,**kwargs):
        values = iter(results)
        async def call(body):
            self.sent.append(self.now)
            return next(values)
        async def wait(n):
            self.now += n
        return b.Runner(self.db,call,clock=lambda:self.now,sleep=wait,**kwargs)

    def run_one(self,runner,job=None):
        return asyncio.run(runner.execute(job or self.job,"D32"))

    def test_cache_and_cost(self):
        a = self.run_one(self.runner(self.reply()))
        self.assertEqual(a["checked"]["status"],"candidate")
        self.assertEqual(self.run_one(self.runner()),a)
        self.assertEqual(b.balances(self.db),(8000,0))
        self.assertEqual(len(self.sent),1)

    def test_archive(self):
        b.archive(self.db,self.plan)
        b.archive(self.db,self.plan)
        j = next(j for j,s in self.plan if s=="D21")
        rec = asyncio.run(self.runner().execute(j,"D21"))
        self.assertEqual([r["origin"] for r in rec["rounds"]],["archive"]*3)
        self.assertEqual(len(rec["checked"]["items"]),4)
        self.assertEqual(b.balances(self.db),(0,0))

    def test_resume_after_split(self):
        job = dict(self.job,mode="split")
        run = self.runner(self.reply(self.anchor))
        asyncio.run(run.call(job,"split",{}))
        self.db.close()
        self.db=b.ledger(self.path)
        self.addCleanup(self.db.close)
        result = self.run_one(self.runner(self.reply()),job)
        self.assertEqual([r["step"] for r in result["rounds"]],["split","enrich"])
        self.assertEqual(len(self.sent),2)

    def test_interrupted_reservation(self):
        key,body=b.request(self.job,"direct",{})
        self.runner().reserve(key,b.task_key(self.job),"direct",body)
        self.db.close()
        self.db=b.ledger(self.path)
        self.addCleanup(self.db.close)
        self.assertEqual(self.run_one(self.runner())["state"],"unknown")
        self.assertGreater(b.balances(self.db)[1],0)

    def test_technical_limit_across_restarts(self):
        out=self.run_one(self.runner(*[dict(state="retry",code="connect")]*4))
        self.assertEqual(out["state"],"failed")
        self.assertEqual(self.run_one(self.runner())["state"],"failed")
        self.assertEqual(len(self.sent),4)
        for a,c,d in zip(self.sent,self.sent[1:],(5,15,45)):
            self.assertGreaterEqual(c-a,d)

    def test_rate_limit(self):
        r=self.runner(dict(state="limited",http=429,delay=35),self.reply())
        self.run_one(r)
        self.assertGreaterEqual(self.sent[1]-self.sent[0],35)
        self.assertEqual(r.capacity,1)

    def test_double_spend_guard(self):
        key,body=b.request(self.job,"direct",{})
        r=self.runner(budget=b.cost(*b.estimate(body)))
        self.assertEqual(r.reserve(key,"a","direct",body),1)
        self.now+=65
        with self.assertRaisesRegex(b.StopJob,"budget"):
            r.reserve("new","b","direct",body)
        self.assertEqual(sum(b.balances(self.db)),r.budget)

    def test_semantic_review_limit(self):
        malformed=dict(self.reply(),reply="bad")
        rec=self.run_one(self.runner(malformed,malformed))
        self.assertEqual(len(rec["rounds"]),2)
        self.assertEqual(rec["checked"]["status"],"needs_review")
        self.assertGreaterEqual(self.sent[1]-self.sent[0],3)

    def test_truncated_output(self):
        result=self.run_one(self.runner(self.reply(finish="length")))
        self.assertEqual(result["state"],"incomplete")
        self.assertNotIn("checked",result)

    def test_identity(self):
        changed=deepcopy(self.job)
        changed["targets"][0]["start"]+=1
        self.assertNotEqual(b.task_key(changed),b.task_key(self.job))
        self.assertNotEqual(b.request(self.job,"review",{"issues":["X"]})[0],
                            b.request(self.job,"review",{"issues":["Y"]})[0])
        self.assertEqual(b.task_key(self.job),b.task_key(dict(self.job,job_id="other")))

    def test_http_failures(self):
        async def check():
            for status,code,want in [(429,"Throttling.RateQuota","limited"),
                                     (429,"insufficient_quota","blocked"),(401,"bad","blocked"),
                                     (400,"bad","invalid"),(503,"ServiceUnavailable","retry")]:
                def stub(req):
                    return httpx.Response(status,json={"error":{"code":code}})
                async with httpx.AsyncClient(transport=httpx.MockTransport(stub)) as client:
                    self.assertEqual((await b.send(client,"fake-secret",{}))["state"],want)
            def lost(req):
                raise httpx.ReadTimeout("test")
            async with httpx.AsyncClient(transport=httpx.MockTransport(lost)) as client:
                self.assertEqual((await b.send(client,"fake-secret",{}))["state"],"unknown")
        asyncio.run(check())

    def test_tokens_per_minute(self):
        key,body=b.request(self.job,"direct",{})
        r=self.runner(tpm=sum(b.estimate(body)))
        r.reserve(key,"a","direct",body)
        self.now+=5
        self.assertEqual(r.reserve("b","b","direct",body),55)

    def test_readonly_source_isolated(self):
        job = next(j for j,s in self.plan if s == "D52")
        other = job["context_only"][0]
        self.assertEqual(audit.context_hits(dict(quote=other["text"]),job), [other["unit_id"]])
        self.assertFalse(audit.context_hits(dict(quote=job["targets"][0]["text"]),job))

    def test_suggestions_never_add_actors(self):
        j = next(j for j,s in self.plan if s == "D31")
        t = j["targets"][0]
        q = t["text"].split("，",1)[1].split("，保存期")[0]
        item = dict(self.fact,focus="整理归档保存",actors=["地区管理局"],
                    times=["技能考核结束后10个工作日内"],quote=q)
        fact = b.p.parse(j,b.encode({"facts":[item]}),"review")[0][0]
        row = dict(t,body_text=t["text"])
        proposed = audit.suggest_prefix(fact,t,row)
        self.assertTrue(proposed["quote"].startswith("技能考核结束后10个工作日内，"))
        self.assertFalse(audit.suggest_prefix(dict(fact,actors=["另外的单位"]),t,row))
        self.assertEqual(fact["quote"],q)

    def test_network_failure_after_sending(self):
        result=self.run_one(self.runner(dict(state="unknown",code="transport")))
        self.assertEqual(result["state"],"unknown")
        self.assertEqual(self.run_one(self.runner())["state"],"unknown")
        self.assertEqual(len(self.sent),1)
        self.assertGreater(b.balances(self.db)[1],0)

    def test_review_difference(self):
        rec = dict(job_id="job",sample_id="test",rounds=[
            dict(step="enrich",items=[self.fact]),
            dict(step="review",items=[dict(self.fact,actors=[])])])
        row, = audit.review_changes([rec])
        self.assertEqual(row["emptied_fields"][0]["emptied"],{"actors":["民航局"]})
        rec["rounds"][0]["items"].append(self.fact)
        row, = audit.review_changes([rec])
        self.assertEqual(row["comparable"],0)


if __name__ == "__main__":
    unittest.main()
