"""DeepSeek Flash replay for the pinned 24-case panel. Offline unless --live."""
import argparse
import asyncio
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import getpass
import json
import os
import re
import sqlite3
import sys
import time

import httpx
import caac_batch as b
import caac_holdout_run as prior
import caac_prompt_pilot as p

OUT = p.DATA / "context-v2"
DB = OUT / "flash.sqlite3"
URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"
SCALE = 100_000_000
LIMIT = 30_000_000
OPTIONS = dict(model=MODEL, temperature=0, max_tokens=b.MAX_OUTPUT,
               response_format={"type":"json_object"}, thinking={"type":"disabled"})


def cost(n_in,n_out,hits=0):
    # Upper estimate at peak rates, units of 1e-8 yuan. Never assume a cache hit.
    if not 0 <= hits <= n_in or n_out < 0:
        raise ValueError("Invalid usage")
    return 200*(n_in-hits)+4*hits+800*n_out


def ledger(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA synchronous=FULL;
    CREATE TABLE IF NOT EXISTS calls(
        id TEXT PRIMARY KEY, sample TEXT, step TEXT, state TEXT, start REAL, elapsed REAL,
        reserved INTEGER, spent INTEGER, usage TEXT, reply TEXT, http INTEGER, response_id TEXT,
        UNIQUE(sample,step));
    CREATE TABLE IF NOT EXISTS results(sample TEXT PRIMARY KEY, record TEXT);
    """)
    with db:
        db.execute("UPDATE calls SET state='unknown' WHERE state='sending'")
    return db


class Stopped(Exception):
    pass


def totals(db):
    return tuple(db.execute("SELECT coalesce(sum(spent),0),coalesce(sum(reserved),0) FROM calls").fetchone())


def payload(messages,limit=b.MAX_OUTPUT):
    return dict(OPTIONS,messages=messages,max_tokens=limit)


class Session:
    def __init__(self,db,client=None,secret=None):
        self.db,self.client,self.secret = db,client,secret
        self.stop = None
        self.used = set()

    async def ask(self,sid,step,body):
        db = self.db
        key = b.fingerprint([URL,sid,step,body])
        self.used.add(key)
        row = db.execute("SELECT * FROM calls WHERE sample=? AND step=?",(sid,step)).fetchone()
        if row:
            if row["id"] != key:
                raise ValueError("Changed input requires a new ledger")
            if row["state"]!="success":
                raise Stopped(row["state"])
            u = json.loads(row["usage"])
            if row["spent"]!=cost(u["input"],u["output"],u["hits"]):
                raise ValueError("Invalid cached spend")
            return row["reply"],u,key
        if not self.client:
            raise Stopped("missing")
        n,m = b.estimate(body)
        if n+m>60000:
            raise Stopped("too_large")
        while True:
            if self.stop:
                raise Stopped(self.stop)
            spent,held = totals(db)
            if spent+held+cost(n,m)>LIMIT:
                if db.execute("SELECT 1 FROM calls WHERE state='sending'").fetchone():
                    await asyncio.sleep(.5)
                    continue
                self.stop="budget"
                raise Stopped(self.stop)
            now=time.time()
            recent=db.execute("SELECT start,usage FROM calls WHERE start>? ORDER BY start",(now-60,)).fetchall()
            # Reserve enough room for outstanding calls before dispatching more.
            tokens=sum((u["input"]+u["output"] if (u:=json.loads(r["usage"] or 'null')) else 16000)
                       for r in recent)
            wait=max(0,recent[-1]["start"]+3-now) if recent else 0
            if recent and (len(recent)>=20 or tokens+n+m>60000):
                wait=max(wait, min(1,recent[0]["start"]+60-now))
            if not wait:
                break
            await asyncio.sleep(wait)
        with db:
            db.execute("INSERT INTO calls(id,sample,step,state,start,reserved,spent) VALUES(?,?,?,'sending',?,?,0)",
                       (key,sid,step,now,cost(n,m)))
        state,code,spent,hold,reply,use,rid="unknown",None,0,cost(n,m),None,None,None
        try:
            response=await self.client.post(URL,json=body,headers={"Authorization":"Bearer "+self.secret})
            code=response.status_code
            if self.secret.encode() in response.content:
                raise ValueError("Reflected credential")
            if code==200:
                obj=response.json()
                choice,u=obj["choices"][0],obj["usage"]
                raw=choice["message"]["content"]
                usage=dict(input=u["prompt_tokens"],output=u["completion_tokens"],
                           hits=u.get("prompt_cache_hit_tokens",0),finish=choice["finish_reason"],
                           model=obj["model"])
                if not isinstance(raw,str) or "flash" not in usage["model"].lower():
                    raise ValueError("Unexpected response")
                spent=cost(usage["input"],usage["output"],usage["hits"])
                use,reply,rid,state,hold=b.encode(usage),raw,str(obj.get("id","")),"success",0
            elif 400<=code<500:
                state,hold="http_"+str(code),0
        except (httpx.HTTPError,ValueError,KeyError,IndexError,TypeError):
            pass
        with db:
            db.execute("""UPDATE calls SET state=?,http=?,spent=?,reserved=?,elapsed=?,reply=?,usage=?,
                          response_id=? WHERE id=?""",
                       (state,code,spent,hold,round(time.time()-now,3),reply,use,rid,key))
        if state!="success":
            self.stop=state
            raise Stopped(state)
        return reply,usage,key

    async def extract(self,job,sid):
        rec=dict(sample_id=sid,job_id=job["job_id"],route=p.route(job),rounds=[],model=MODEL,
                 prompt_sha256=b.PROMPT_SHA,review_status="pending")
        step,extra=rec["route"],{}
        while True:
            try:
                text,u,key=await self.ask(sid,step,payload(p.messages(job,step,**extra)))
            except Stopped as exc:
                return dict(rec,state=str(exc),issues=[str(exc)])
            items,issues=p.parse(job,text,step,extra.get("anchors"))
            rec["rounds"].append(dict(step=step,key=key,origin="success",usage=u,items=items,issues=issues))
            if u["finish"]!="stop":
                return dict(rec,state="incomplete",issues=["finish_"+str(u["finish"])])
            if step=="split" and not issues:
                step,extra="enrich",dict(anchors=p.stripped(items))
            elif issues and step!="review":
                step,extra="review",dict(draft=p.stripped(items),issues=issues)
            else:
                rec.update(state="success",issues=issues)
                rec["checked"]=p.audit_final(job,rec)
                return rec

    async def panel(self,plan):
        queue=iter(plan)
        results={}
        async def worker():
            for job,sid in queue:
                rec=await self.extract(job,sid)
                results[sid]=rec
                if self.client:
                    with self.db:
                        self.db.execute("INSERT OR REPLACE INTO results VALUES(?,?)",(sid,b.encode(rec)))
                    print(sid,rec["state"],len(rec["rounds"]),totals(self.db),flush=True)
                else:
                    row=self.db.execute("SELECT record FROM results WHERE sample=?",(sid,)).fetchone()
                    if row is None or json.loads(row[0])!=rec:
                        raise ValueError("Incomplete ledger or replay mismatch "+sid)
        await asyncio.gather(worker(),worker())
        if not self.client:
            accepted={r[0] for r in self.db.execute("SELECT id FROM calls WHERE step!='resolve' AND state='success'")}
            if not accepted<=self.used:
                raise ValueError("Orphan calls")
        return [results[s] for _,s in plan]


def summary(db):
    rows=list(db.execute("SELECT * FROM calls ORDER BY start"))
    use=[json.loads(r["usage"]) for r in rows if r["state"]=="success"]
    paid,held=totals(db)
    def multiplier(timestamp):
        dt=datetime.fromtimestamp(timestamp,timezone(timedelta(hours=8)))
        # Weekday public holidays in a peak window are conservatively counted as peak.
        return 1 if dt.weekday()<5 and (9<=dt.hour<12 or 14<=dt.hour<18) else .5
    timed=sum(max(multiplier(r["start"]),multiplier(r["start"]+(r["elapsed"] or 0)))*r["spent"]
              for r in rows)
    return dict(model=MODEL,reported=dict(Counter(u["model"] for u in use)),calls=len(rows),
                timed_yuan=timed/SCALE,
                elapsed_seconds=round(max((r["start"]+(r["elapsed"] or 0) for r in rows),default=0)
                                      -min((r["start"] for r in rows),default=0),3),
                steps=dict(Counter(r["step"] for r in rows)),states=dict(Counter(r["state"] for r in rows)),
                tokens={k:sum(u[k] for u in use) for k in ("input","output","hits")},
                peak_yuan=paid/SCALE,held_yuan=held/SCALE,limit_yuan=LIMIT/SCALE)


def credential():
    secret=os.getenv("DEEPSEEK_API_KEY")
    if not secret:
        secret=getpass.getpass("DeepSeek API key: ") if sys.stdin.isatty() else sys.stdin.readline().strip()
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]{16,150}",secret):
        raise SystemExit("Missing DeepSeek credential")
    return secret


async def live(plan,db):
    key=credential()
    async with httpx.AsyncClient(timeout=httpx.Timeout(110,connect=12),trust_env=False,
                                 follow_redirects=False) as client:
        runner=Session(db,client,key)
        await runner.panel(plan)
        print(summary(db))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    plan,_=prior.frozen()
    if args.live:
        if os.name!="nt":
            os.umask(0o077)
        OUT.mkdir(exist_ok=True)
        with b.exclusive(OUT/"flash.lock"), closing(ledger(DB)) as db:
            asyncio.run(live(plan,db))
    elif DB.exists():
        with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory=sqlite3.Row
            records=asyncio.run(Session(db).panel(plan))
            print(Counter(x["state"] for x in records),summary(db))
    else:
        print("Offline verification passed",len(plan))
