"""Only the 24 frozen jobs may be sent. The default mode verifies the ledgers offline."""
import argparse
import asyncio
from contextlib import closing
from collections import Counter
import json
import os
import httpx

import caac_validation as v
import caac_role_run as rr
import caac_role_links as roles
import caac_action_run as ar
import caac_action_links as links
import caac_flash as flash
import caac_batch as b

p,h=v.p,v.h
A_DB,R_DB=v.OUT/"actions.sqlite3",v.OUT/"roles.sqlite3"
MAX=30_000_000
LABEL_SHA="798de6d26b33e4546236ed4c32cf5642cce1156c2e13295e230f219922a8033c"


def check(panel,labels):
    h.require(p.sha(v.PANEL.read_bytes())==labels["panel_sha256"] and
              p.sha(v.LABELS.read_bytes())==LABEL_SHA,"Reference or panel changed")
    samples=panel["samples"]
    h.require(len(samples)==len(labels["samples"])==24,"Size drift")
    for k in ("source_id","file_sha256","sample_id"):
        h.require(len({s[k] for s in samples})==24,"Repeated "+k)
    h.require(not set(panel["excluded_sources"]) & {s["source_id"] for s in samples},"Leakage")
    for s,label in zip(samples,labels["samples"],strict=True):
        seg=s["job"]["targets"][0]
        text=seg["text"]
        h.require((s["sample_id"],seg["body_sha256"],seg["unit_id"])==
                  (label["sample_id"],label["body_sha256"],label["unit_id"]),"Wrong label")
        h.require(seg["start"]==0 and p.sha(text.encode())==seg["body_sha256"],"Partial target")
        h.require(p.sha((p.DATA/"2026-12-15"/s["path"]).read_bytes())==s["file_sha256"],"Source changed")
        for event in label["reference"]:
            h.require(event["kind"] in ("要求","后果"),"Unknown action class")
            for start,end,word in [event["focus"]]+[v for field in p.LISTS[:-1] for v in event[field]]:
                h.require(0<=start<end<=len(text) and text[start:end]==word,"Reference span drift")
    h.require(len({b.task_key(x["job"]) for x in samples})==len(samples),"Duplicate task")


def frozen(create=False):
    panel=json.loads(v.PANEL.read_bytes())
    labels=json.loads(v.LABELS.read_bytes())
    check(panel,labels)
    h.require(panel==json.loads(json.dumps(v.select())),"Unexpected sample selection")
    paths=[p.ROOT/"scripts"/(n+".py") for n in v.FILES]+[v.PANEL,v.LABELS,p.TEMPLATES,
              p.KG/"02-关系类型表-v0.2.json",p.KG/"03-属性字典草案.json",h.PANEL,p.SAMPLES]
    lock=dict(files={f.relative_to(p.ROOT).as_posix():p.sha(f.read_bytes()) for f in paths},
              seed=v.SEED,source="caac-validation-v5",model=flash.MODEL,limit_yuan=MAX/flash.SCALE)
    if create:
        h.require(not A_DB.exists() and not R_DB.exists(),"Cannot freeze after extraction")
        h.save(v.LOCK,lock)
    h.require(lock==json.loads(v.LOCK.read_bytes()),"Frozen code or data changed")
    return [(s["job"],s["sample_id"]) for s in panel["samples"]]


def role_plan(plan,base):
    jobs=rr.by_job(base)
    return [(j,s) for j,s in plan if any(f.get("action") and f["status"]!="quarantine"
            for f in jobs.get(j["job_id"],[]))]


async def extract(plan,adb,rdb,client=None,secret=None):
    # One aggregate ceiling even when resuming a partly completed run.
    old=flash.LIMIT
    try:
        flash.LIMIT=MAX-sum(flash.totals(rdb))
        action_records=await ar.Session(adb,client,secret).panel(plan)
        base=links.build(plan,action_records)
        reviewed=[r["sample_id"] for r in action_records if any(x["step"]=="review" for x in r["rounds"])]
        next_plan=role_plan(plan,base)
        flash.LIMIT=MAX-sum(flash.totals(adb))
        session=rr.Session(rdb,rr.by_job(base),client,secret,reviewed=reviewed)
        role_records=await session.panel(next_plan)
        h.require(not any(r["sample_id"] in reviewed and len(r["rounds"])>1 for r in role_records),"Review cap")
    finally:
        flash.LIMIT=old
    usage=dict(actions=flash.summary(adb),roles=flash.summary(rdb),limit_yuan=MAX/flash.SCALE,
               action_states=dict(Counter(r["state"] for r in action_records)),
               role_states=dict(Counter(r["state"] for r in role_records)))
    for k in ("peak_yuan","timed_yuan","held_yuan","calls"):
        usage[k]=usage["actions"][k]+usage["roles"][k]
    return base,action_records,role_records,usage


async def run(live=False):
    plan=frozen()
    if live:
        if os.name!="nt":
            os.umask(0o077)
        v.OUT.mkdir(exist_ok=True)
        with b.exclusive(v.OUT/"validation.lock"), closing(flash.ledger(A_DB)) as adb, closing(flash.ledger(R_DB)) as rdb:
            secret=flash.credential()
            async with httpx.AsyncClient(timeout=httpx.Timeout(110,connect=12),trust_env=False,
                                         follow_redirects=False) as client:
                result=await extract(plan,adb,rdb,client,secret)
    else:
        with closing(rr.read_db(A_DB)) as adb,closing(rr.read_db(R_DB)) as rdb:
            result=await extract(plan,adb,rdb)
    return (plan,*result)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--freeze",action="store_true")
    mode.add_argument("--live",action="store_true")
    args=parser.parse_args()
    if args.freeze:
        print("Frozen",len(frozen(True)),p.sha(v.LOCK.read_bytes()))
    else:
        print(asyncio.run(run(args.live))[-1])
