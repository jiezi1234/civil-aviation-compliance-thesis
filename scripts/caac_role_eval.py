"""Reproduce the fixed action, semantic role and scoped role comparisons without network calls."""
import asyncio
from collections import Counter
import json

import caac_action_eval as action_eval
import caac_holdout_score as score
import caac_role_run as run
import caac_role_scope as scope
import caac_role_links as links

OUT = run.OUT
SHEET = run.p.KG/"19-角色作用范围逐项回归.md"


def semantic_metrics(plan,base,records,labels):
    """Uncorrected model output. Exclude its pending decisions, project to legacy fields only."""
    jobs = run.by_job(base)
    results = []
    for (job,sid),rec,label in zip(plan,records,labels["samples"],strict=True):
        slots = run.rc.inventory(job,jobs[job["job_id"]])["slots"]
        if sid != rec["sample_id"] or sid != label["sample_id"]:
            raise ValueError("Unaligned role scores")
        predicted = []
        for n,s in slots.items():
            fields = {k:[] for k in score.ROLES}
            for item in rec["links"]:
                if item["slot"]==n and not item["pending"] and item["role"] in scope.FIELDS:
                    fields[scope.FIELDS[item["role"]]].append((item["start"],item["end"],item["text"]))
            predicted.append(dict(kind=s["kind"],focus=(s["start"],s["end"],s["verb"]),**fields))
        ref = score.units(label["reference"])
        raw = score.units(predicted)
        results.append({k:score.compare(ref[k],raw[k]) for k in ("action","relation","complete",*score.ROLES)})
    return {k:score.metrics(*(sum(v[k][f] for v in results) for f in ("tp","fp","fn"))) for k in results[0]}


def errors(rows,key):
    return Counter((r["sample_id"],kind,tuple(action),role,tuple(term)) for r in rows
                   for (kind,action),role,term in r["errors"]["relation"][key])


def metrics(plan,base,records,usage,bundle,preview,labels):
    original,before = action_eval.regression(labels,base)
    previous = json.loads((run.prior.OUT/"回归统计.json").read_bytes())
    if original["all"] != previous["after"]["all"]:
        raise ValueError("Original action regression changed")
    raw = semantic_metrics(plan,base,records,labels)
    current,after = action_eval.regression(labels,bundle)
    if not current["all"]["scores"]["action"]==raw["action"]==original["all"]["scores"]["action"]:
        raise ValueError("Action score changed")
    e0,e1 = (errors(x,"extra") for x in (before,after))
    m0,m1 = (errors(x,"missed") for x in (before,after))
    changes = dict(recovered=sum((m0-m1).values()),lost=sum((m1-m0).values()),
                   removed=sum((e0-e1).values()),introduced=sum((e1-e0).values()))
    decisions = bundle["role_decisions"]
    counts = dict(decisions=dict(Counter(r["status"] for r in decisions)),
                  selected=dict(Counter(r["role"] for r in decisions if r["status"]==scope.APPLY)),
                  pending_actions=len(preview["action_nodes"]),role_groups=len(preview["role_groups"]),
                  edges=dict(Counter(r["relation_type"] for r in preview["graph"]["edges"])))
    report = dict(before=original,model_only=raw,after=current,usage=usage,changes=changes,counts=counts,
                  ledger_sha256=run.p.sha(run.DB.read_bytes()),reference_sha256=run.flash.prior.LABEL_SHA)
    return report,dict(before=before,after=after)


def pct(v):
    return "—" if v is None else f"{v:.1%}"


def sheet(details,bundle):
    lines = ["# 附件 19　角色作用范围逐项回归","",
             "[回到正文](../19-角色边界与作用范围实现及回归.md)　[角色判断明细](../../../../data/caac/roles-v4/角色判断.json)　"
             "[评分差异](../../../../data/caac/roles-v4/评分差异.json)　[候选子图](../../../../data/caac/roles-v4/候选角色子图.json)","",
             "按第 17 篇冻结的动作逐条对照。各列为旧版 → 本轮的严格 F1，横线表示没有分母。"
             "参考为 AI 预标注，未决项不作为肯定关系。位置从正文首字符起计为零，区间左闭右开。","",
             "| 样本 | 角色关系 | 主体 | 接收及处理对象 | 时间 | 材料 | 条件 | 完整事件 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for a,b in zip(details["before"],details["after"],strict=True):
        cells = [" → ".join(pct(v["scores"][k]["f1"]) for v in (a,b))
                 for k in ("relation","actors","recipients","times","materials","conditions","complete")]
        lines.append("| "+a["sample_id"]+" | "+" | ".join(cells)+" |")
    lines += ["","## 仍有差异的关系","",
              "| 样本 | 方向 | 动作及起点 | 字段 | 原文及区间 |","| --- | --- | --- | --- | --- |"]
    for row in details["after"]:
        for side,label in (("missed","参考漏项"),("extra","输出多项")):
            for (kind,anchor),role,(a,b,value) in row["errors"]["relation"][side]:
                field = run.rc.FIELDS[role]
                lines.append(f'| {row["sample_id"]} | {label} | {kind} · {anchor[2]}({anchor[0]}) | {field} | {value} [{a},{b}) |')
    lines += ["","## 范围待核的联系",""]
    lookup = {f["fact_id"]:f for f in bundle["facts"]}
    for d in bundle["role_decisions"]:
        if d["status"]==scope.HOLD:
            f = lookup[d["fact_id"]]
            reason = {"uncertain_shared_time":"是否共用时间待核","cross_branch":"来自另一条件分支"}.get(
                d["reason"],d["reason"])
            lines.append(f'- {d["sample_id"]}　{f["fact"]["focus"]}　{d["role"]}　{d["text"]}　{reason}')
    lines += ["","## 依附于条件、材料或内层行为的时间","",
              "下列时间保留在原文证据中，未写成外层动作的办理时限。",""]
    for d in bundle["role_decisions"]:
        if d["status"]==scope.APPLY and d.get("host_id"):
            host = bundle["spans"][d["host_id"]]["quote"]
            focus = lookup[d["fact_id"]]["fact"]["focus"]
            lines.append(f'- {d["sample_id"]}　{focus}　{d["role"]}　{d["text"]}　→　{host}')
    SHEET.write_bytes(("\n".join(lines)+"\n").encode())


def main():
    plan,base,records,usage = asyncio.run(run.run())
    bundle = links.build(plan,base,records)
    preview = links.preview(plan,bundle)
    labels = json.loads(run.flash.prior.h.LABELS.read_bytes())
    report,details = metrics(plan,base,records,usage,bundle,preview,labels)
    for name,content in (("模型记录",records),("角色判断",bundle),("候选角色子图",preview),
                         ("回归统计",report),("评分差异",details)):
        run.batch.write_json(OUT/(name+".json"),content)
    sheet(details,bundle)
    print(report["changes"], report["counts"])
    for key in ("action","relation","complete",*score.ROLES):
        print(key, " -> ".join(pct(v[key]["f1"]) for v in
              (report["before"]["all"]["scores"],report["model_only"],report["after"]["all"]["scores"])))


if __name__=="__main__":
    main()
