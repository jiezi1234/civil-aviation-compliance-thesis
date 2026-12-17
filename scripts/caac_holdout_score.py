"""Exact mention and relation scoring against the sealed, pre-inference reference."""
from collections import Counter, defaultdict
from contextlib import closing
import json
import sqlite3

import caac_batch as batch
import caac_holdout as h
import caac_holdout_run as run
from caac_prompt_pilot import LISTS

ROLES = LISTS[:-1]
TYPES = dict(actors="Actor", recipients="Actor", materials="Material", conditions="Condition",
             exceptions="Condition", times="Time")
NAMES = dict(actors="责任主体",recipients="接收方或被处理方",materials="材料",conditions="条件",
             exceptions="例外",times="期限或时间",action="动作",mention="实体提及",relation="角色关系",
             complete="动作及六类角色全部匹配",relaxed="角色关系（忽略位置）",
             focuses="动作（忽略位置）",coref="显式指代及简称",number="数值限定",要求="要求",后果="后果")
COREF = {"alias","system","possessive","previous_scope","same_noun","exception"}
SHEET = h.p.KG / "13-独立样本逐条评估.md"


def metrics(tp, fp, fn):
    def ratio(x,y):
        return round(x/y,6) if y else None
    return dict(tp=tp,fp=fp,fn=fn,precision=ratio(tp,tp+fp),recall=ratio(tp,tp+fn),
                f1=ratio(2*tp,2*tp+fp+fn))


def compare(expected, actual):
    left, right = Counter(expected), Counter(actual)
    return metrics(sum((left & right).values()),sum((right-left).values()),sum((left-right).values()))


def span(s):
    return s["start_offset"],s["end_offset"],s["quote"]


def location(f,field,i,value,spans):
    support = f["field_support"].get(f"{field}[{i}]")
    if support is not None:
        if support["mode"]=="literal":
            hits = support["locations"]
            if len(hits)==1:
                a,b = hits[0]
                return a,b,value
        else:
            choices = [l for l in f["links"] if l["status"]=="linked"
                       and l["field"]==f"{field}[{i}]" and not l["part_ids"]]
            if len(choices)==1:
                s = spans[choices[0]["source_id"]]
                h.require(value==s["quote"],"Wrong linked value")
                return span(s)
    return -1,-1,value


def as_event(f,spans):
    raw = f["fact"]
    event = dict(kind=raw["kind"],focus=location(f,"focus",0,raw["focus"],spans))
    for field in ROLES:
        event[field] = [location(f,field,i,value,spans) for i,value in enumerate(raw[field])]
    return event


def units(events):
    # Within an article, one text mention can serve multiple actions. Relations retain multiplicity.
    u = defaultdict(list)
    mentions = set()
    for ev in events:
        anchor = (ev["kind"],tuple(ev["focus"]))
        u["action"].append(anchor)
        u[ev["kind"]].append(anchor)
        u["focuses"].append((ev["kind"],ev["focus"][2]))
        arguments = []
        for role in ROLES:
            for term in ev[role]:
                term = tuple(term)
                relation = (anchor,role,term)
                mentions.add((TYPES[role],term))
                arguments.append((role,term))
                u["relation"].append(relation)
                u["relaxed"].append((ev["kind"],ev["focus"][2],role,term[2]))
                u[role].append(relation)
        u["complete"].append((anchor,tuple(sorted(arguments))))
    u["mention"] = sorted(mentions)
    return u


def diff(left,right):
    return list((Counter(left)-Counter(right)).elements())


def evaluate(ref,candidates,spans):
    selected = [f for f in candidates if f["fact"]["kind"] in ("要求","后果")]
    events = [as_event(f,spans) for f in selected]
    gold = units(ref["reference"])
    pred = units(events)
    # Secondary error analysis only. Never change the denominators of the end-to-end scores.
    common = set(gold["action"]) & set(pred["action"])
    for u in (gold,pred):
        u["roles_on_matched_actions"] = [edge for edge in u["relation"] if edge[0] in common]
    # Score explicit mentions by both endpoints. Ellipsis and scope links have a separate task.
    gold["coref"] = [(tuple(x),tuple(y)) for x,y in ref["coreference"]]
    pred["coref"] = sorted({(span(spans[l["mention_id"]]),span(spans[l["source_id"]]))
                            for f in candidates for l in f["links"]
                            if l["status"]=="linked" and l["rule"] in COREF})
    hits = []
    for anchor,limit in ref["limits"]:
        target, = [g for g in ref["reference"] if g["focus"]==anchor]
        matched = any(e["kind"]==target["kind"] and tuple(anchor)==tuple(e["focus"]) and
                      any(limit[2] in word and any(x<=limit[0] and y>=limit[1]
                          for x,y in f["field_support"].get(f"qualifiers[{i}]",{}).get("locations",[]))
                          for i,word in enumerate(f["fact"]["qualifiers"]))
                      for e,f in zip(events,selected))
        hits.append(dict(anchor=anchor,limit=limit,hit=matched))
    scores = {k:compare(gold[k],pred[k]) for k in
              ["action","要求","后果","mention","relation",*ROLES,"complete","coref","relaxed","focuses",
               "roles_on_matched_actions"]}
    errors = {k:dict(missed=diff(gold[k],pred[k]),extra=diff(pred[k],gold[k]))
              for k in ("action","relation","coref")}
    return dict(sample_id=ref["sample_id"],scores=scores,errors=errors,numbers=hits,
                predicted=events,other_kinds=dict(Counter(f["fact"]["kind"] for f in candidates if
                                                        f["fact"]["kind"] not in ("要求","后果"))))


def aggregate(results):
    out = {}
    for k in results[0]["scores"]:
        out[k] = metrics(*(sum(d["scores"][k][m] for d in results) for m in ("tp","fp","fn")))
    return dict(samples=len(results),scores=out,number_hits=sum(n["hit"] for d in results for n in d["numbers"]),
                number_targets=sum(len(d["numbers"]) for d in results),
                unmatched_kinds=dict(sum((Counter(d["other_kinds"]) for d in results),Counter())))


def analyze(labels,facts,spans,stats):
    grouped = defaultdict(list)
    for f in facts:
        h.require(f["review_status"]=="pending", "Unreviewed only")
        grouped[f["sample_id"]].append(f)
    h.require(set(grouped)<=set(r["sample_id"] for r in labels["samples"]), "Foreign output")
    panel = json.loads(h.PANEL.read_bytes())["samples"]
    report = dict(run=stats)
    errors = {}
    for scope,allowed in [("all",None),("direct",{"direct"}),("supported",{"direct","multi"})]:
        results = []
        for r,s in zip(labels["samples"],panel,strict=True):
            sid = r["sample_id"]
            current = [f for f in grouped[sid] if not allowed or f["status"] in allowed]
            result = evaluate(r,current,spans)
            result.update(group=s["group"],section=s["section"],route=s["route"],
                          evidence=dict(Counter(f["status"] for f in current)))
            results.append(result)
        errors[scope] = results
        summary = aggregate(results)
        summary["breakdown"] = {axis:{v:aggregate([d for d in results if d[axis]==v])
                                    for v in sorted({d[axis] for d in results})}
                                for axis in ("group","section","route")}
        report[scope] = summary
    return report,errors

def pct(n):
    return "—" if n is None else f"{n:.1%}"


def mark(term):
    a,b,value = term
    return value.replace("|","｜").replace("\n","<br>") + (f" [{a},{b})" if a>=0 else " [位置未定]")


def show(typ,v):
    if typ=="action":
        return v[0]+" · "+mark(v[1])
    if typ=="coref":
        return mark(v[0])+" → "+mark(v[1])
    return mark(v[0][1])+" → "+NAMES[v[1]]+" → "+mark(v[2])


def worksheet(report,errors,labels):
    panel = json.loads(h.PANEL.read_bytes())["samples"]
    lines = ["# 独立样本逐条评估","",
             "[研究记录](../13-独立样本验证与知识抽取质量评估.md)　[预标注](./13-独立样本参考标注.json)　[机器可读差异](../../../../data/caac/holdout-v1/逐条差异.json)","",
             "按抽取前冻结的参考标注评分，尚未经专家签核。区间从目标条文首字符算起，右端不含。位置未定表示没有唯一可用的原文区间。",
             "表中分数为严格匹配 F1。下方差异按全部输出计算，错位、边界不同和语义误判都会产生差异。角色关系必须同时对齐动作位置。","",
             "| 样本 | 诊断分组 | 参考动作 | 输出动作 | 动作 F1 | 主体关系 F1 | 角色关系 F1 | 证据筛选后关系 F1 |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for d,e in zip(errors["all"],errors["supported"]):
        s = d["scores"]
        a = s["action"]
        lines.append(f'| {d["sample_id"]} | {d["group"]} | {a["tp"]+a["fn"]} | {a["tp"]+a["fp"]} | '
                     f'{pct(a["f1"])} | {pct(s["actors"]["f1"])} | {pct(s["relation"]["f1"])} | '
                     f'{pct(e["scores"]["relation"]["f1"])} |')
    for d,s,ref in zip(errors["all"],panel,labels["samples"]):
        r = s["job"]["targets"][0]
        lines.extend(["",f'## {s["sample_id"]}　{r["title"]} · {r["label"]}',"",
                      "> "+r["text"].replace("\n","\n> "),"",
                      "**预标注说明**　"+ref["note"],"",
                      "**参考动作**　"+"、".join(mark(v["focus"]) for v in ref["reference"]),"",
                      "**输出动作**　"+("、".join(mark(v["focus"]) for v in d["predicted"]) or "无"),""])
        if d["other_kinds"]:
            lines.append("另有非考核类型　"+"、".join(k+str(v)+" 项" for k,v in d["other_kinds"].items()))
        for k,val in d["errors"].items():
            for field,label in [("missed","参考中未命中"),("extra","输出中未对齐")]:
                if val[field]:
                    lines.extend(["",f'**{NAMES[k]} · {label}**',""])
                    lines.extend("- "+show(k,v) for v in val[field])
        if d["numbers"]:
            lines.extend(["","**指定数值的原文和动作定位**",""])
            lines.extend("- "+mark(n["anchor"])+" → "+mark(n["limit"])+("（命中）" if n["hit"] else "（未命中）")
                         for n in d["numbers"])
        if all(not values for val in d["errors"].values() for values in val.values()):
            lines.extend(["","动作、角色和指代对照未发现差异。"])
    return "\n".join(lines)+"\n"


def main():
    plan,labels = run.frozen()
    with closing(sqlite3.connect(run.DB.as_uri()+"?mode=ro",uri=True)) as db:
        facts,spans,stats = run.export(db,plan)
    report,errors = analyze(labels,facts,spans,stats)
    batch.write_json(h.OUT/"评估统计.json",report)
    batch.write_json(h.OUT/"逐条差异.json",errors)
    SHEET.write_bytes(worksheet(report,errors,labels).encode())
    print(stats["evidence"])
    for scope in ("all","direct","supported"):
        print(scope, {k:pct(report[scope]["scores"][k]["f1"]) for k in ("action","mention","relation","complete")})


if __name__ == "__main__":
    main()
