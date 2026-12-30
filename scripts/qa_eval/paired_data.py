"""Read the two arms back in registered order. This module makes no calls to a model."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re

from .link_regression import check_health
from .originals import check_originals, read_rows
from .paired_protocol import COMMITS, REPORT, locked, order
from .paired_run import calls, instrument_hashes
from .protocol import check, fingerprint, load, save_new, sha
from .replay import ROW_FIELDS, audited_rows

PRIVATE = re.compile(r'"(?:token|api_key|request_id|session_id|authorization|cookie)"\s*:|'
                     r'Bearer |sk-[a-z0-9]{16,}|PRIVATE KEY-----',re.I)


def fixed():
    data,groups = locked()
    check(fingerprint(load(REPORT/"prior.json"))==data["isolation"]["prior"], "Prior file inventory drift")
    check(instrument_hashes()==data["freeze"]["scripts"], "Pre-registered implementation drift")
    cases = {c["id"]:c for c in data["cases"]+data["extra"]}
    return data,groups,cases


def validate_part(log,arm,p,tasks,lock,previous):
    head,end = log[0],log[-1]
    check(head["kind"]=="start" and end.get("kind")=="end" and end["sessions"]==len(tasks)
          and head["arm"]==arm and head["part"]==p, "Unexpected block")
    check(head["lock"]==fingerprint(lock) and head["commit"]==lock["commits"][arm]
          and head["requests"]==fingerprint(tasks) and fingerprint(head["code"])==lock["runtime"][arm],
          "Run binding")
    check_health(head["health"],arm=="before")
    stamp = datetime.fromisoformat(head["started"])
    check(previous <= stamp,"Block out of order")
    observed = {}
    for task,row in zip(tasks,log[1:-1],strict=True):
        check(task["key"]==row["key"] and row["request_sha256"]==fingerprint(task)
              and row["key"] not in observed and len(row["turns"])==len(task["messages"]),
              "Wrong question, repeated or skipped")
        observed[row["key"]] = row["turns"]
        for t in row["turns"]:
            check(t["ms"]>=0 and type(t["history_ok"]) is bool, "Invalid timing or missing history")
            for tool in t["runtime"].get("tools",[]):
                if "candidate_ids" in tool:
                    check(tool["candidate_ids"]==t["retrieval"].get("hits",[])[:5],"Candidate log drift")
        finish = datetime.fromisoformat(row["ended"])
        check(stamp<=finish,"Non-monotonic row")
        stamp = finish
    last = datetime.fromisoformat(end["finished"])
    check(last>=stamp and end["calls"]==sum(calls(t) for group in observed.values() for t in group),
          "Incomplete model accounting")
    return observed,last


def parse(s):
    check(not PRIVATE.search(s),"Private fields prohibited in study export")
    return [json.loads(l) for l in s.splitlines()]


def read_blocks(work=None, partial=False):
    data,parts,cases = fixed()
    lock = data["freeze"]
    previous = datetime.fromisoformat(lock["frozen"])
    payloads = {a:[] for a in COMMITS}
    runs = {a:{} for a in COMMITS}
    budget = Counter()
    time = []
    indices = Counter()
    if work is None:
        merged = {a:parse((REPORT/(a+".jsonl")).read_text("utf8")) for a in COMMITS}
    for arm,p in order():
        size = len(parts[p])+2
        if work is not None:
            f = work/(arm+"-"+p+".jsonl")
            if partial and not f.is_file():
                break
            raw = f.read_text("utf8")
            log = parse(raw)
            payloads[arm].append(raw)
        else:
            offset = indices[arm]
            log = merged[arm][offset:offset+size]
            indices[arm] += size
        batch,previous = validate_part(log,arm,p,parts[p],lock,previous)
        check(not runs[arm].keys() & batch.keys(),"Duplicate run")
        runs[arm].update(batch)
        budget[arm] += log[-1]["calls"]
        time.append(dict(arm=arm,part=p,start=log[0]["started"],end=log[-1]["finished"],
                         stages=log[-1]["calls"],cases=len(batch)))
    if not partial:
        for arm in COMMITS:
            check(len(runs[arm])==166 and sum(map(len,runs[arm].values()))==192 and
                  budget[arm]<=lock["budget"], "Arm incomplete")
            if work is None:
                check(indices[arm]==len(merged[arm]), "Trailing events")
            else:
                with (REPORT/(arm+".jsonl")).open("x",encoding="utf8",newline="\n") as f:
                    f.write("".join(payloads[arm]))
    return cases,runs,time


def texts(cases,runs,source=False):
    refs = [r for c in cases.values() for r in c["sources"]+([c["alternative"]] if "alternative" in c else [])]
    turns = {f"{a}/{k}":ts for a,arm in runs.items() for k,ts in arm.items()}
    ids = {r["unit_id"] for r in refs} | {c["unit_id"] for ts in turns.values() for t in ts for c in t["citations"]}
    ids.update(k for ts in turns.values() for t in ts for path in t["paths"] for step in path
               for k,_,_,_ in step["spans"])
    if source:
        raw = read_rows(ids)
        rows = {u:{k:r[k] for k in ROW_FIELDS} for u,r in raw.items()}
        pages = check_originals(raw,turns)
    else:
        rows,pages = load(REPORT/"articles.json"),load(REPORT/"originals.json")
    audited_rows(rows,refs,ids)
    check(pages.keys()==rows.keys(),"Incomplete page audit")
    for u,item in pages.items():
        r=rows[u]
        check(item["file_verified"] and item["body_sha256"]==r["body_sha256"]
              and item["file_sha256"]==r["file_sha256"] and item["source"]==r["url"],
              "Article/source mismatch")
        for x in item["excerpts"]:
            check(x["digest"]==sha(r["body_text"][x["start"]:x["end"]]),"Quoted span drift")
    return rows,pages


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_mutually_exclusive_group()
    sub.add_argument("--ingest",type=Path)
    sub.add_argument("--pages",action="store_true")
    arg=parser.parse_args()
    cases,runs,parts=read_blocks(arg.ingest)
    rows,pages=texts(cases,runs,bool(arg.ingest or arg.pages))
    if arg.ingest:
        save_new(REPORT/"articles.json",rows)
        save_new(REPORT/"originals.json",pages)
    if arg.pages:
        check(texts(cases,runs)==(rows,pages),"Local archive changed")
    print(len(parts), "blocks", len(rows),"units",Counter(r["body_match"] for r in pages.values()))


if __name__=="__main__":
    main()
