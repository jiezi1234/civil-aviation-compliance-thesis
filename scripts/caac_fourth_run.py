"""Run only the frozen fourth panel and keep the existing shared 0.30 yuan ceiling."""
import argparse
import asyncio
from contextlib import closing
import json
import os

import httpx
import caac_fourth_panel as v
import caac_fourth_reference as reference
import caac_third_run as third
import caac_role_run as rr
import caac_flash as flash
import caac_batch as batch

p,require=v.p,v.h.require
A_DB,R_DB=v.OUT/"actions.sqlite3",v.OUT/"roles.sqlite3"
MAX=third.MAX
LABEL_SHA="bae3773cf32bd57f95e8944a295e226905f6a32593f1b8dbe5f19a3e94c351c7"


def check(panel,labels):
    require(p.sha(v.PANEL.read_bytes())==labels["panel_sha256"] and
            p.sha(v.LABELS.read_bytes())==LABEL_SHA and labels==reference.generate(),"Reference changed")
    samples=panel["samples"]
    require(len(samples)==len(labels["samples"])==24 and len(labels["probes"])==35,"Size drift")
    for k in ("source_id","file_sha256","sample_id"):
        require(len({s[k] for s in samples})==len(samples),"Repeated "+k)
    require(not set(panel["excluded_sources"]) & {s["source_id"] for s in samples},"Leakage")
    for s,label in zip(samples,labels["samples"],strict=True):
        seg=s["job"]["targets"][0]
        text=seg["text"]
        require((s["sample_id"],seg["body_sha256"],seg["unit_id"])==
                (label["sample_id"],label["body_sha256"],label["unit_id"]),"Wrong reference")
        require(seg["start"]==0 and seg["end"]==len(text) and p.sha(text.encode())==seg["body_sha256"],"Partial target")
        require(p.sha((p.DATA/"2026-12-15"/s["path"]).read_bytes())==s["file_sha256"],"Changed source")
        events=label["reference"]
        require(events and len({tuple(e["focus"]) for e in events})==len(events),"Repeated anchor")
        for event in events:
            require(event["kind"] in ("要求","后果"),"Unknown kind")
            for a,b,w in [event["focus"]]+[x for field in p.LISTS[:-1] for x in event[field]]:
                require(0<=a<b<=len(text) and text[a:b]==w,"Wrong reference slice")
    for probe in labels["probes"]:
        row=next(s for s in labels["samples"] if s["sample_id"]==probe["sample"])
        require(probe["indices"] and all(0<=i<len(row["reference"]) for i in probe["indices"]),"Bad probe")
    require(len({batch.task_key(x["job"]) for x in samples})==len(samples),"Duplicate task")


def frozen(create=False):
    panel=json.loads(v.PANEL.read_bytes())
    labels=json.loads(v.LABELS.read_bytes())
    check(panel,labels)
    require(panel==json.loads(json.dumps(v.select())),"Selection changed")
    prior=json.loads(v.third.LOCK.read_bytes())["files"]
    require(all(p.sha((p.ROOT/f).read_bytes())==sha for f,sha in prior.items()),"Historical input drift")
    extra=("caac_clause_structure caac_main_actions caac_main_eval caac_quote_locator caac_link_isolation "
           "caac_local_evidence caac_local_eval caac_scope_patterns caac_subject_scope caac_subject_eval "
           "caac_fourth_panel caac_fourth_reference caac_fourth_run caac_fourth_eval").split()
    paths=[p.ROOT/"scripts"/(n+".py") for n in extra]+[v.third.LOCK,v.PANEL,v.LABELS,v.pp.DB,
        p.DATA/"quality-2026-12-15/首轮人工核对.csv",v.pp.OUT/"合批对照计划.jsonl"]
    lock=dict(files={**prior,**{f.relative_to(p.ROOT).as_posix():p.sha(f.read_bytes()) for f in paths}},
              seed=v.SEED,source="caac-independent-v13",model=flash.MODEL,limit_yuan=MAX/flash.SCALE,
              baseline="evidence-v11",treatment="subjects-v12",samples=24)
    if create:
        require(not A_DB.exists() and not R_DB.exists(),"Cannot freeze after extraction")
        v.h.save(v.LOCK,lock)
    require(lock==json.loads(v.LOCK.read_bytes()),"Frozen files changed")
    return [(s["job"],s["sample_id"]) for s in panel["samples"]]


async def run(live=False):
    plan=frozen()
    if live:
        if os.name!="nt":
            os.umask(0o077)
        v.OUT.mkdir(exist_ok=True)
        secret=flash.credential()
        with batch.exclusive(v.OUT/"validation.lock"),closing(flash.ledger(A_DB)) as adb,closing(flash.ledger(R_DB)) as rdb:
            async with httpx.AsyncClient(timeout=httpx.Timeout(110,connect=12),trust_env=False,
                                         follow_redirects=False) as client:
                result=await third.extract(plan,adb,rdb,client,secret)
    else:
        with closing(rr.read_db(A_DB)) as adb,closing(rr.read_db(R_DB)) as rdb:
            result=await third.extract(plan,adb,rdb)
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
