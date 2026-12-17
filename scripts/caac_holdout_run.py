"""Run only the fixed independent panel. Default verifies and replays locally, never contacts a model."""
import argparse
import asyncio
from collections import Counter
from contextlib import closing
import json
import os
import sqlite3
import httpx

import caac_batch as b
import caac_batch_audit as audit
import caac_evidence_links as links
import caac_fact_guard as guard
import caac_holdout as h
import caac_prompt_pilot as p

LABEL_SHA = "c8fe8c6dd21152ea43435431c121d2b2c85e470aa1fc0d0035a105b0f79ac2a8"
DB = h.OUT / "holdout.sqlite3"
LIMIT = 3_000_000


def frozen(check_sources=True):
    raw = h.LABELS.read_bytes()
    h.require(p.sha(raw)==LABEL_SHA, "Reference changed")
    labels = json.loads(raw)
    h.require(p.sha(h.PANEL.read_bytes())==labels["panel_sha256"], "Sample plan changed")
    h.require(p.sha(p.TEMPLATES.read_bytes())==b.PROMPT_SHA==labels["prompt_sha256"], "Prompt changed")
    for k,v in labels["scripts"].items():
        h.require(p.sha((p.ROOT/"scripts"/(k+".py")).read_bytes())==v, f"Frozen script changed: {k}")
    panel = json.loads(h.PANEL.read_bytes())
    samples = panel["samples"]
    if check_sources:
        h.require(h.select()==panel, "Sampling drift")
        for s in samples:
            path = p.DATA/"2026-12-15"/s["path"]
            h.require(p.sha(path.read_bytes())==s["file_sha256"], f'Source drift {s["sample_id"]}')
    plan = [(s["job"],s["sample_id"]) for s in samples]
    h.require(len(plan)==len({b.task_key(j) for j,_ in plan})==len(labels["samples"])==24, "Size")
    h.require(not {b.task_key(j) for j,_ in plan} & {b.task_key(j) for j,_ in b.load_plan()}, "Development overlap")
    for (job,sid), ref in zip(plan,labels["samples"]):
        seg = job["targets"][0]
        h.require((sid,seg["unit_id"],seg["body_sha256"]) ==
                  (ref["sample_id"],ref["unit_id"],ref["body_sha256"]), "Misaligned keys")
        def verify(sp):
            a,z,value = sp
            h.require(0<=a<z<=len(seg["text"]) and seg["text"][a:z]==value, "Wrong reference position")
        for fact in ref["reference"]:
            verify(fact["focus"])
            for key in p.LISTS[:-1]:
                for sp in fact[key]:
                    verify(sp)
        for pair in ref["coreference"]+ref["limits"]:
            for sp in pair:
                verify(sp)
    return plan, labels


async def run(db, plan):
    from dotenv import dotenv_values
    d = dotenv_values(p.ROOT/".env",interpolate=False)
    config = lambda k: os.environ.get(k) or d.get(k) or ""
    key = config("DASHSCOPE_API_KEY")
    h.require(key and config("DASHSCOPE_BASE_URL").rstrip("/")==p.BASE_URL and
              config("CHAT_MODEL")==b.MODEL, "Model configuration mismatch")
    with closing(sqlite3.connect(b.DB.as_uri()+"?mode=ro",uri=True)) as prior:
        h.require(sum(b.balances(prior))+LIMIT <= b.LIMIT, "Cumulative limit")
    async with httpx.AsyncClient(timeout=httpx.Timeout(100,connect=12), trust_env=False,
                                 follow_redirects=False) as client:
        await b.Runner(db, lambda body: b.send(client,key,body), budget=LIMIT).run(plan)


def replay(db, plan):
    db.row_factory = sqlite3.Row
    h.require(db.execute("PRAGMA integrity_check").fetchone()[0]=="ok","Corrupt ledger")
    records = []
    tasks = {b.task_key(j) for j,_ in plan}
    calls = [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY started,rowid")]
    for r in calls:
        h.require(r["task"] in tasks and r["attempt"]>0, "Foreign call")
        if r["usage"]:
            r["usage"] = json.loads(r["usage"])
    ok = [r for r in calls if r["state"]=="success"]
    index = {r["key"]:r for r in ok}
    h.require(len(ok)==len(index),"Double billing")
    for job,sid in plan:
        row = db.execute("SELECT * FROM jobs WHERE task=?", (b.task_key(job),)).fetchone()
        h.require(row and row["record"] and row["label"]==job["job_id"] and row["sample"]==sid,
                  "Incomplete ledger")
        rec = json.loads(row["record"])
        h.require((rec["state"],rec["sample_id"],rec["job_id"])==(row["state"],sid,job["job_id"]),
                  "Incorrect ledger row")
        audit.replay(job,rec,index)
        records.append(rec)
    h.require({r["key"] for rec in records for r in rec["rounds"]} == set(index), "Unaccounted requests")
    spent,held = b.balances(db)
    h.require(spent+held<=LIMIT,"Budget violation")
    stats = dict(samples=len(plan), states=dict(Counter(r["state"] for r in records)),
                 calls=len(calls), steps=dict(Counter(r["step"] for r in calls)),
                 transport=dict(Counter(r["state"] for r in calls)),
                 input_tokens=sum(r["usage"]["input"] for r in ok),
                 output_tokens=sum(r["usage"]["output"] for r in ok),
                 elapsed_seconds=round(max((r["started"]+r["seconds"] for r in calls),default=0)-
                                       min((r["started"] for r in calls),default=0),3),
                 estimated_yuan=spent/b.SCALE, held_yuan=held/b.SCALE, limit_yuan=LIMIT/b.SCALE,
                 model=b.MODEL, reference_sha256=LABEL_SHA, prompt_sha256=b.PROMPT_SHA)
    return records,stats


def export(db, plan):
    records,stats = replay(db,plan)
    print(b.encode(stats))
    completed = [r for r in records if r["state"]=="success"]
    rows,_,_ = guard.build(plan,completed)
    facts,spans = links.build(plan,rows)
    stats["evidence"] = links.summary(facts,spans)
    for filename, obj in [("运行统计",stats),("任务记录",records),("逐项候选",facts),("证据片段",spans)]:
        b.write_json(h.OUT/(filename+".json"),obj)
    return facts,spans,stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true",help="Run/resume the 24 pinned public samples only")
    args = parser.parse_args()
    plan,_ = frozen()
    print("Verified", len(plan), "independent samples", flush=True)
    if args.live:
        if os.name!="nt":
            os.umask(0o077)
        h.OUT.mkdir(exist_ok=True)
        with b.exclusive(h.OUT/"run.lock"), closing(b.ledger(DB)) as db:
            asyncio.run(run(db,plan))
            export(db,plan)
    elif DB.exists():
        with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
            export(db,plan)


if __name__=="__main__":
    main()
