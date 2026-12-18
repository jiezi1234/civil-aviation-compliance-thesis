"""Paired QA scoring for reviewed questions, two frozen runs and blinded response judgements."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from datetime import date
import json
import math
from pathlib import Path
import re
from statistics import mean, median

import caac_source_graph as sg
from caac_source_graph import ensure

CATEGORIES = {"clause","entity","condition","multihop","insufficient","conflict"}
DECISIONS = {"answer","insufficient","conflict","clarify"}
REQUIRED = {"snapshot","base_model","prompt_sha256","generator_settings","k","question_sha256","evidence_tokens"}
SCHEMA = sg.ROOT / "docs/思路总结/知识图谱/附件/02-关系类型表-v0.2.json"


def sha(x):
    return sg.digest(sg.pack(x))


def nonblank(x):
    return type(x) is str and bool(x.strip())


def index(items):
    ensure(type(items) is list and all(type(i) is dict and nonblank(i.get("id")) for i in items), "Missing ID")
    result = {i["id"]:i for i in items}
    ensure(len(result)==len(items), "Duplicate IDs")
    return result


def ratio(a,b):
    return round(a/b,6) if b else None


def evidence(db, item):
    row = sg.get_clause(db,item["unit_id"],verify=False)
    ensure(item["body_sha256"]==row["body_sha256"] and item["file_sha256"]==row["file_sha256"]
           and item["doc_version_id"]==row["doc_version_id"], "Unpinned citation")
    sg.span(row["body_text"],item["start"],item["end"],item["quote"])
    return item["unit_id"]


def route(cites, steps, allowed):
    ensure(type(steps) is list, "Bad path")
    visited, trace = set(), []
    for step in steps:
        a,b,rel,refs = (step[k] for k in ("src","dst","rel","proofs"))
        ensure(type(refs) is list and all(type(r) is int and 0<=r<len(cites) for r in refs), "Dangling proof")
        ensure(rel in allowed and a!=b and a not in visited and b not in visited and
               (not trace or trace[-1][2]==a), "Disconnected or cyclic path")
        ensure({a,b} == {cites[i] for i in refs}, "Both endpoints need proof")
        trace.append((a,rel,b))
        visited.add(a)
    return tuple(trace)


def reference(db, r, allowed):
    ensure(r["category"] in CATEGORIES and r["decision"] in DECISIONS and nonblank(r["question"]) and
           nonblank(r["reference"]) and nonblank(r["reviewer"]) and r["status"]=="approved", "Unreviewed question")
    date.fromisoformat(r["as_of"])
    if r["category"] in ("conflict","insufficient"):
        ensure(r["category"]==r["decision"],"Wrong negative class")
    if r["category"] in ("clause","entity"):
        ensure(r["decision"]=="answer","Direct and entity items require an answer")
    if r["category"]=="multihop":
        ensure(r["decision"]=="answer","Multi-hop metric requires answerable items")
    groups = []
    for bundle in r["alternatives"]:
        units = [evidence(db,c) for c in bundle["citations"]]
        chain = route(units,bundle["path"],allowed)
        ensure(bool(units) and (r["category"]!="multihop" or len(chain)>=2),"Short gold path")
        ensure(r["category"]!="conflict" or len(set(units))>=2,"Conflict must cite both sources")
        groups.append((set(units),chain))
    ensure(groups or r["decision"] in ("insufficient","clarify"),"Missing gold evidence")
    return groups


def scrutinize(db, ex, k, allowed):
    issues = []
    ensure(ex["decision"] in DECISIONS and nonblank(ex["answer"]), "Missing system response")
    ensure(type(ex["elapsed_ms"]) in (int,float) and math.isfinite(ex["elapsed_ms"]) and ex["elapsed_ms"]>=0,
           "Missing end-to-end timing")
    found = ex["retrieved"]
    ensure(type(found) is list and len(found)==len(set(found))<=k and all(nonblank(u) for u in found),
           "Repeated or over-budget retrieval")
    for uid in found:
        sg.get_clause(db,uid,verify=False)
    cites = []
    for c in ex["citations"]:
        try:
            uid = evidence(db,c)
            ensure(uid in found, "Unretrieved citation")
            cites.append(uid)
        except (KeyError, ValueError, TypeError):
            cites.append(None)
            issues.append("invalid_citation")
    if ex["decision"]=="answer" and not cites:
        issues.append("answer_without_evidence")
    if ex["decision"]=="conflict" and len({e for e in cites if e})<2:
        issues.append("unsubstantiated_conflict")
    try:
        chain = route(cites,ex["path"],allowed)
    except (KeyError, ValueError, TypeError):
        chain = ()
        issues.append("invalid_path")
    return cites, chain, set(found), issues


def arm(db, gold, bundles, run, judgements, allowed):
    rows = index(run["items"])
    ensure(set(rows)==set(gold), "Dropped question")
    questions = []
    for key, g in gold.items():
        ex = rows[key]
        cites, chain, found, issues = scrutinize(db,ex,run["config"]["k"],allowed)
        answer_key = sha(ex)
        j = judgements.get(answer_key)
        ensure(j and j["question_sha256"]==sha(g) and j.get("status")=="approved" and nonblank(j.get("reviewer")),
               "No matching blinded adjudication")
        ratings = j["citation_support"]
        ensure(type(ratings) is list and len(ratings)==len(cites) and
               all(type(v) is bool for v in [j["correct"],j["critical"],j["path_valid"],*ratings]), "Bad ratings")
        supported = sum(bool(u) and ok for u,ok in zip(cites,ratings,strict=True))
        if supported!=len(cites):
            issues.append("unsupported_citation")
        positive = g["decision"]=="answer"
        answered = ex["decision"]=="answer"
        same_mode = ex["decision"]==g["decision"]
        recall = max((len(units & found)/len(units) for units,_ in bundles[key]),default=None)
        complete = any(units.issubset(set(cites)) and path==chain for units,path in bundles[key])
        multihop = g["category"]=="multihop"
        chain_ok = complete and j["path_valid"] and not issues and answered
        critical = j["critical"] or (answered and (not positive or bool(issues) or
                    (multihop and not chain_ok) or (bool(chain) and not j["path_valid"])))
        correct = bool(j["correct"] and same_mode and not critical and not issues and
                       (not multihop or chain_ok) and (not chain or j["path_valid"])
                       and (g["decision"]!="conflict" or complete))
        questions.append(dict(id=key,category=g["category"],positive=positive,answered=answered,
                              correct=correct,decision_match=same_mode,recall=recall,citations=len(cites),
                              supported=supported,critical=critical,issues=issues,
                              chain_complete=chain_ok if multihop else None,elapsed_ms=ex["elapsed_ms"]))
    return dict(overall=summary(questions), groups={k:summary([x for x in questions if x["category"]==k])
                for k in sorted({q["category"] for q in questions})}, items=questions)


def summary(items):
    n = len(items)
    positive = [q for q in items if q["positive"]]
    negative = [q for q in items if not q["positive"]]
    recall = [q["recall"] for q in items if q["recall"] is not None]
    chain = [q["chain_complete"] for q in items if q["chain_complete"] is not None]
    elapsed = sorted(x["elapsed_ms"] for x in items)
    return dict(n=n, accuracy=ratio(sum(q["correct"] for q in items),n),
                answerable_accuracy=ratio(sum(q["correct"] for q in positive),len(positive)),
                coverage=ratio(sum(q["answered"] for q in positive),len(positive)),
                selective_accuracy=ratio(sum(q["correct"] and q["answered"] for q in items),
                                         sum(q["answered"] for q in items)),
                recall_at_k=round(mean(recall),6) if recall else None, retrieval_n=len(recall),
                citation_support=ratio(sum(q["supported"] for q in items),sum(q["citations"] for q in items)),
                chain_complete=ratio(sum(chain),len(chain)), chain_n=len(chain),
                unsafe_answers=sum(q["answered"] for q in negative), negative_n=len(negative),
                negative_accuracy=ratio(sum(q["correct"] for q in negative),len(negative)),
                critical=sum(int(q["critical"]) for q in items),
                latency_ms=dict(p50=median(elapsed),p95=elapsed[math.ceil(n*.95)-1]))


def compare(db, dataset, left, right, marks, *, formal=True):
    ensure(dataset["snapshot"]==sg.SNAPSHOT and left["method"]=="vector" and right["method"]=="graph_vector",
           "Wrong experiment")
    gold = index(dataset["items"])
    ensure(gold and len({(q["question"].strip(),q["as_of"]) for q in gold.values()})==len(gold), "Repeated questions")
    if formal:
        ensure(dataset["split"]=="test" and len(gold)>=100 and {r["category"] for r in gold.values()}==CATEGORIES
               and all(nonblank(dataset.get(k)) for k in ("isolation_review","frozen_at")), "Incomplete final benchmark")
        ensure(any(q["decision"]=="answer" for q in gold.values()), "No answerable items")
        sg.verify(db)
    else:
        ensure(dataset["split"]=="development", "Development data only")
    cfg = left["config"]
    ensure(cfg==right["config"] and set(cfg)==REQUIRED and cfg["snapshot"]==sg.SNAPSHOT
           and cfg["question_sha256"]==sha(dataset) and type(cfg["k"]) is int and cfg["k"]>0
           and type(cfg["evidence_tokens"]) is int and cfg["evidence_tokens"]>0 and nonblank(cfg["base_model"])
           and re.fullmatch(r"[0-9a-f]{64}",cfg["prompt_sha256"]) and type(cfg["generator_settings"]) is dict,
           "Unpaired configuration or input")
    schema = json.loads(SCHEMA.read_bytes())
    allowed = {r["code"] for r in schema["relations"] if r["from"]=="ClauseVersion" and "ClauseVersion" in r["to"]}
    bundles = {k:reference(db,r,allowed) for k,r in gold.items()}
    for run in (left,right):
        ensure(all(type(x["evidence_tokens"]) is int and 0<=x["evidence_tokens"]<=cfg["evidence_tokens"]
                   for x in run["items"]), "Evidence budget exceeded")
    required = {sha(x) for r in (left,right) for x in r["items"]}
    ensure(required==set(marks), "Unmatched adjudication set")
    results = {r["method"]:arm(db,gold,bundles,r,marks,allowed) for r in (left,right)}
    flips = Counter((a["correct"],b["correct"]) for a,b in zip(results["vector"]["items"],
                    results["graph_vector"]["items"],strict=True))
    return dict(split=dataset["split"],data_sha=sha(dataset),config=cfg,arms=results,
                wins=flips[False,True],losses=flips[True,False],ties=flips[True,True]+flips[False,False],
                permits_publication=False)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("questions","vector","graph","judgements"):
        parser.add_argument(name,type=Path)
    options = parser.parse_args()
    data = [json.loads(p.read_bytes()) for p in (options.questions,options.vector,options.graph,options.judgements)]
    with closing(sg.readonly()) as db:
        print(sg.pack(compare(db,*data)))
