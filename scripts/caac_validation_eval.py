"""Blind comparison with fixed denominators, paired resampling and role-specific checks."""
import asyncio
import json
import random
from collections import Counter, defaultdict
from copy import deepcopy

import caac_validation_run as run
import caac_holdout_score as score

v,p,h,b=run.v,run.p,run.h,run.b


def final_bundle(plan,base,records):
    # Keep failed jobs in the denominator. Carry immutable actions but no role claims on failed tasks.
    success={r["sample_id"]:r for r in records if r["state"]=="success" and not r["issues"]}
    accepted=[(j,s) for j,s in plan if s in success]
    grouped=[f for f in base["facts"] if f["sample_id"] in success]
    result=run.roles.build(accepted,dict(base,facts=grouped),[success[s] for j,s in accepted])
    for f in base["facts"]:
        if f["sample_id"] in success:
            continue
        copy=deepcopy(f)
        if f["fact"]["kind"] in ("要求","后果"):
            for key in score.ROLES:
                copy["fact"][key]=[]
            copy["status"]="hold"
            copy["remaining"].append("unavailable_role_pass")
        result["facts"].append(copy)
    return result


def evaluate(labels,bundle,supported=False):
    by_sample=defaultdict(list)
    for f in bundle["facts"]:
        if not supported or f["status"] in ("direct","multi"):
            by_sample[f["sample_id"]].append(f)
    results=[]
    for sample in labels["samples"]:
        row=score.evaluate(sample,by_sample[sample["sample_id"]],bundle["spans"])
        row["scores"].pop("coref")
        row["errors"].pop("coref")
        row.pop("numbers")
        row["scores"]["position"]=score.compare([tuple(e["focus"]) for e in sample["reference"]],
                                               [tuple(e["focus"]) for e in row["predicted"]])
        results.append(row)
    return results


def summary(rows):
    return {k:score.metrics(*(sum(r["scores"][k][m] for r in rows) for m in ("tp","fp","fn")))
            for k in rows[0]["scores"]}


def paired(before,after):
    rng=random.Random(20261217)
    n=len(before)
    def f1(rows,ix):
        tp,fp,fn=(sum(rows[i]["scores"]["relation"][k] for i in ix) for k in ("tp","fp","fn"))
        return 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None
    values=[]
    for _ in range(5000):
        ix=[rng.randrange(n) for _ in range(n)]
        x,y=f1(before,ix),f1(after,ix)
        if x is not None and y is not None:
            values.append(y-x)
    values.sort()
    return dict(seed=20261217,draws=len(values),low=values[int(.025*len(values))],
                high=values[int(.975*len(values))]) if values else None


def probes(labels,bundle,rows):
    results=[]
    for item in labels["probes"]:
        sid,test=item["sample"],item["test"]
        row=next(x for x in rows if x["sample_id"]==sid)
        decisions=[r for r in bundle["role_decisions"] if r["sample_id"]==sid and r["status"]=="applies"]
        events=[f for f in bundle["facts"] if f["sample_id"]==sid and f.get("action")]
        if test in ("exceptions","times"):
            m=row["scores"][test]
            ok=m["tp"]>0 and m["fp"]+m["fn"]==0
        elif test=="collab":
            ok=any(d["role"]=="协作" and d["text"]==item["term"] and any(
                f["fact_id"]==d["fact_id"] and f["fact"]["focus"]==item["focus"] for f in events)
                for d in decisions) and not any(d["role"] in ("接收","执行") and item["term"] in d["text"]
                                              for d in decisions)
        elif test=="negative":
            ok=any(f["fact"]["focus"]==item["focus"] for f in events) and not any(
                f["fact"]["focus"] in ("配合","协同","共享","协同共享") for f in events) and not any(
                d["role"]=="协作" for d in decisions)
        elif test=="alternatives":
            m=row["scores"]["conditions"]
            ok=m["tp"]==5 and m["fp"]+m["fn"]==0 and any(
                g["axis"]=="conditions" and g["logic"]=="any" and len(g["alternatives"])==5
                for f in events for k in f["action"]["group_ids"] for g in [bundle["groups"][k]])
        else:
            raise ValueError("Unrecognized probe")
        results.append(dict(item,passed=ok))
    return results


def analyze(plan,base,act,roles,usage):
    panel=json.loads(v.PANEL.read_bytes())
    labels=json.loads(v.LABELS.read_bytes())
    after=final_bundle(plan,base,roles)
    before_rows=evaluate(labels,base)
    after_rows=evaluate(labels,after)
    full=summary(after_rows)
    h.require(summary(before_rows)["action"]==full["action"],"Action drift")
    def breakdown(key):
        tags=[s[key] for s in panel["samples"]]
        return {name:dict(n=tags.count(name),before=summary([r for k,r in zip(tags,before_rows) if k==name]),
                         after=summary([r for k,r in zip(tags,after_rows) if k==name]))
                for name in sorted(set(tags))}
    check=probes(labels,after,after_rows)
    report=dict(samples=len(plan),usage=usage,before=summary(before_rows),after=full,
                supported=summary(evaluate(labels,after,True)),paired=paired(before_rows,after_rows),
                section=breakdown("section"),group=breakdown("group"),probes=check,
                evidence=dict(Counter(f["status"] for f in after["facts"] if f["fact"]["kind"] in ("要求","后果"))),
                roles=dict(Counter(r["status"] for r in after["role_decisions"])),
                lock=p.sha(v.LOCK.read_bytes()),ledgers={q.name:p.sha(q.read_bytes()) for q in (run.A_DB,run.R_DB)})
    details=dict(before=before_rows,after=after_rows)
    for name,obj in (("动作记录",act),("角色记录",roles),("动作证据",base),("角色证据",after),
                     ("评分差异",details),("独立评估统计",report)):
        b.write_json(v.OUT/(name+".json"),obj)
    return report


if __name__=="__main__":
    result=analyze(*asyncio.run(run.run()))
    for name in ("action","relation","complete",*score.ROLES):
        print(name,result["before"][name]["f1"],result["after"][name])
    print(result["paired"],result["usage"]["calls"],result["usage"]["peak_yuan"])
