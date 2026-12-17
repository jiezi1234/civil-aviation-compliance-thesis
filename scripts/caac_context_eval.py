"""Side-by-side, offline by default. Raw provider records and frozen v1 scores are read-only."""
import argparse
import asyncio
from collections import Counter,defaultdict
from contextlib import closing
import json
import sqlite3
import httpx

import caac_batch as batch
import caac_batch_audit as audit
import caac_context as context
import caac_flash as flash
import caac_holdout_run as base
import caac_holdout_score as score

OUT=flash.OUT
SHEET=base.p.KG/"15-双模型逐条对照.md"


def context_scores(refs,spans,labels):
    """Direct pairs are independent of extraction and count once per target, not once per fact."""
    def end(x):
        return score.span(spans[x])
    expected={(r["sample_id"],tuple(m),tuple(s)) for r in labels["samples"] for m,s in r["coreference"]}
    found={(r["sample_id"],end(r["mention_id"]),end(r["source_id"])) for r in refs if r["status"]=="linked"}
    return dict(scores=score.compare(expected,found),states=dict(Counter(x["status"] for x in refs)),
                missed=sorted(expected-found),extra=sorted(found-expected))


def stats(labels,rows,spans):
    by_id=defaultdict(list)
    for f in rows:
        by_id[f["sample_id"]].append(f)
    all_rows=[score.evaluate(r,by_id[r["sample_id"]],spans) for r in labels["samples"]]
    supported=[score.evaluate(r,[f for f in by_id[r["sample_id"]] if f["status"] in ("multi","direct")],
                              spans) for r in labels["samples"]]
    full=score.aggregate(all_rows)
    # The original scorer recognizes a fixed set of old fact rules only. Keep that metric separate.
    return dict(evidence=dict(Counter(f["status"] for f in rows)),all=full,supported=score.aggregate(supported)),all_rows


def distinguish_reference_metrics(summary,details,pairs):
    """Retain v1 fact-only results and expose the separate v2 target-level metric."""
    for group in ("all","supported"):
        scores=summary[group]["scores"]
        scores["fact_only_coref"]=scores.pop("coref")
    for row in details:
        row["scores"]["fact_only_coref"]=row["scores"].pop("coref")
        row["errors"]["fact_only_coref"]=row["errors"].pop("coref")
    summary["target_level_coref"]=pairs["scores"]


def audit_proposals(labels,rows,decisions,spans):
    # A diagnostic only. Never copy even a matching subject into an extracted fact.
    actions={(r["sample_id"],event["kind"],tuple(event["focus"])):event["actors"]
             for r in labels["samples"] for event in r["reference"]}
    kinds={r["fact_id"]:r["fact"]["kind"] for r in rows}
    audit_rows=[]
    for d in decisions:
        if d["role"]!="proposed_actor" or d["status"]!="candidate":
            continue
        key=(d["sample_id"],kinds[d["fact_id"]],score.span(spans[d["action_id"]]))
        expected=actions.get(key)
        matched=any(list(score.span(spans[x])) in (expected or []) for x in d["candidate_ids"])
        audit_rows.append(dict(sample_id=key[0],index=d["index"],action=key[2],
                               aligned=expected is not None,contains_reference=matched))
    return audit_rows


def build(plan,records):
    guarded,_,_=base.guard.build(plan,records)
    source,spans=base.links.build(plan,guarded)
    improved,expanded,refs,decisions=context.resolve(plan,source,spans)
    return source,spans,improved,expanded,refs,decisions


def review_plan(plan,records,refs,decisions,spans):
    messages={}
    for (job,sid),rec in zip(plan,records,strict=True):
        if sid!=rec["sample_id"] or job["job_id"]!=rec["job_id"]:
            raise ValueError("Wrong task")
        m=context.review_messages(job,rec,refs,decisions,spans)
        if m:
            messages[sid]=m
    return messages


async def review(messages,session):
    results={}
    for sid,m in messages.items():
        try:
            text,u,key=await session.ask(sid,"resolve",flash.payload(m,350))
            if u["finish"]!="stop":
                raise ValueError("Incomplete")
            results[sid]=dict(key=key,opinions=context.validate_review(m,text))
        except flash.Stopped as exc:
            results[sid]=dict(state=str(exc))
        except ValueError:
            results[sid]=dict(state="invalid_review")
    return results


def persist(name,obj):
    batch.write_json(OUT/(name+".json"),obj)


def reconstruct(name,plan,records,labels=None):
    src,spans,new,x,refs,decisions=build(plan,records)
    report=dict(actions_by_state=dict(Counter(d["status"] for d in decisions)),
                linked_rules=dict(Counter(l["rule"] for f in new for l in f["links"] if
                                          l["status"]=="linked")),
                changes=sum(a["status"]!=b["status"] for a,b in zip(src,new)),
                actor_proposals=dict(Counter(d["status"] for d in decisions if d["role"]=="proposed_actor")),
                status=dict(Counter(f["status"] for f in new)))
    messages=review_plan(plan,records,refs,decisions,x)
    report["eligible_reviews"]=list(messages)
    persist(name+"-关联结果",dict(facts=new,spans=x,references=refs,actor_decisions=decisions))
    if labels is not None:
        report["before"],first=stats(labels,src,spans)
        report["after"],last=stats(labels,new,x)
        report["reference_pairs"]=context_scores(refs,x,labels)
        distinguish_reference_metrics(report["after"],last,report["reference_pairs"])
        report["proposal_audit"]=audit_proposals(labels,new,decisions,x)
        persist(name+"-评分差异",dict(before=first,after=last))
    return report,messages


def pct(num):
    return "—" if num is None else f"{num:.1%}"


def sheet(report):
    lines=["# 附件 15　同一批条文上的双模型对照","",
           "[设计](../14-共享主体识别与上下文指代消解机制设计.md)　[结果解读](../15-共享主体与指代消解实现及双模型对照.md)　[汇总数据](../../../../data/caac/context-v2/对照统计.json)","",
           "Q 为 qwen-plus，F 为 deepseek-flash。每格为原规则 → 新规则的严格匹配 F1。无分母记作横线。"
           "动作、主体和角色仅考察要求与后果。指代另按原文片段对计数。","",
           "| 样本 | Q 主体 | F 主体 | Q 角色 | F 角色 |",
           "| --- | ---: | ---: | ---: | ---: |"]
    def read(n):
        return json.loads((OUT/(n+".json")).read_bytes())
    names=["Qwen","Flash"]
    diffs=[read(n+"-评分差异") for n in names]
    outputs=[read(n+"-关联结果") for n in names]
    def change(d,i,k):
        return " → ".join(pct(d[w][i]["scores"][k]["f1"]) for w in ("before","after"))
    for i,r in enumerate(diffs[0]["before"]):
        values=[change(d,i,k) for k in ("actors","relation") for d in diffs]
        lines.append("| "+r["sample_id"]+" | "+" | ".join(values)+" |")
    lines.extend(["","## 目标原文中的指代及简称","",
                  "两组共用同一原文扫描机制。下列记录来自核对后的目标段，未绑定的对象不计命中。",""])
    def display(o,key):
        t=o["spans"][key]
        return f'{t["quote"]} [{t["start_offset"]},{t["end_offset"]})'
    for r in outputs[1]["references"]:
        candidate="、".join(display(outputs[1],x) for x in r["candidates"]) or "无唯一依据"
        lines.append(f'- {r["sample_id"]} · {r["status"]}　{display(outputs[1],r["mention_id"])} → {candidate}')
    for n,o in zip(names,outputs):
        lines.extend(["",f"## {n} 的主体依据与补充意见","",
                      "已关联仅为原有字段补充位置。候选与空缺不进入事实，原文有冲突的字段保留待核。",""])
        labels=dict(linked="已关联",candidate="待核建议",unresolved="未确定")
        for r in o["actor_decisions"]:
            options="、".join(display(o,x) for x in r["candidate_ids"]) or "未能确定"
            lines.append(f'- {r["sample_id"]} / {r["index"]} · {labels[r["status"]]} · {r["rule"]}　'
                         f'{display(o,r["action_id"])} → {options}')
        lines.extend(["","### 该模型仍待核的事实",""])
        for row in o["facts"]:
            if row["status"] in ("hold","quarantine"):
                reasons="、".join(row["remaining"]+row.get("context_warnings",[]))
                lines.append(f'- {row["sample_id"]} / {row["index"]}　{row["fact"]["focus"]}　{reasons}')
    SHEET.write_bytes(("\n".join(lines)+"\n").encode())


async def main(live=False):
    plan,labels=base.frozen()
    OUT.mkdir(exist_ok=True)
    with closing(sqlite3.connect(base.DB.as_uri()+"?mode=ro",uri=True)) as db:
        qrecords,qrun=base.replay(db,plan)
    q,_=reconstruct("Qwen",plan,qrecords,labels)
    q["run"]=qrun
    old=json.loads((base.DB.parent/"评估统计.json").read_bytes())
    if q["before"]["all"]["scores"]!=old["all"]["scores"]:
        raise ValueError("Original scores changed")
    with batch.exclusive(OUT/"flash.lock"), closing(sqlite3.connect(
            flash.DB.as_uri()+("?mode=rw" if live else "?mode=ro"),uri=True)) as db:
        db.row_factory=sqlite3.Row
        if db.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise ValueError("Bad ledger")
        session=flash.Session(db)
        frecords=await session.panel(plan)
        persist("Flash-任务记录",frecords)
        f,messages=reconstruct("Flash",plan,frecords,labels)
        if live and messages:
            async with httpx.AsyncClient(timeout=100,trust_env=False,follow_redirects=False) as client:
                f["review"]=await review(messages,flash.Session(db,client,flash.credential()))
        else:
            f["review"]=await review(messages,session)
        f["run"]=flash.summary(db)
        f["run"]["samples"]=dict(Counter(r["state"] for r in frecords))
    dev,_=reconstruct("开发集",batch.load_plan(),audit.read("任务记录.json"))
    report=dict(Qwen=q,Flash=f,development=dev)
    persist("对照统计",report)
    sheet(report)
    for vendor in ("Qwen","Flash"):
        for stage in ("before","after"):
            scores=report[vendor][stage]["all"]["scores"]
            print(vendor,stage,report[vendor][stage]["evidence"],
                  {k:pct(scores[k]["f1"]) for k in ("action","actors","relation","complete")})
        print(report[vendor]["reference_pairs"]["scores"],report[vendor]["eligible_reviews"])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review",action="store_true",help="Use leftover Flash review slots on eligible tasks")
    asyncio.run(main(parser.parse_args().review))
