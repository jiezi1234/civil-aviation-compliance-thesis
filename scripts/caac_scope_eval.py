"""Reproducible offline regression. Read labels only for scoring, never for scope resolution."""
from collections import Counter
from contextlib import closing
import csv
import sqlite3

import caac_condition_groups as lists
import caac_shared_scope as scope
import caac_event_eval as old

v,score,prev=old.v,old.score,old.prev
OUT=v.p.DATA/scope.VERSION
SHEET=v.p.KG/"23-作用范围与条件组逐项核对.md"
require=v.h.require


def read(name):
    return prev.read(old.OUT/(name+".json"))


def matches(record,term):
    return (record["start_offset"],record["end_offset"],record["quote"])==(
        term["start"],term["end"],term["text"])


def verify(data,preview):
    old.verify(data,preview)
    facts={scope.aid(f):f for f in data["facts"] if f.get("action")}
    spans=data["spans"]
    nodes=preview["action_nodes"]
    proofs={d["evidence_id"] for d in preview["graph"]["evidence"]}
    for d in data["scope_changes"]:
        f=facts[d["action_id"]]
        evidence=d["evidence_ids"]
        require(set(evidence)<=set(f["evidence_ids"]) and all(
            spans[k]["unit_id"]==f["unit_id"] for k in evidence),"Foreign scope")
        require(any(matches(spans[k],d["term"]) for k in evidence),"Lost term")
        if d["from_action"]:
            left=facts[d["from_action"]]
            require(left["unit_id"]==f["unit_id"] and left["target"]==f["target"]
                    and scope.head(left)["end"]<=scope.head(f)["start"] and
                    any(matches(spans[k],scope.head(left)) for k in evidence),"Missing antecedent")
    for gid,g in data["groups"].items():
        if g["axis"]!="conditions":
            continue
        if not g.get("member_evidence"):
            require(not set(g["members"])&nodes.keys(),"Unverified list admitted")
            continue
        members=g["member_evidence"]
        require(g["logic"] in ("any","all") and len(set(members))==len(members)>=2,"Invalid list")
        require(all(matches(spans[k],t) for k,t in zip(members,g["alternatives"],strict=True)),"Wrong item")
        require(all(matches(spans[k],t) for k,t in zip(g["operator_evidence"],g["connectors"],strict=True)),
                "Wrong operator")
        if g["origin"]=="numbered_trigger":
            require(len(g["number_evidence"])==len(members),"Missing item number")
        for aid in g["members"]:
            formula=data["condition_formulas"][aid]
            term=dict(group_id=gid,logic=g["logic"],members=members)
            require(formula["parts"].count(term)==1,"Missing group")
            if aid not in nodes:
                continue
            require(preview["condition_formulas"][aid]==formula and preview["groups"][gid]==g,"Formula drift")
            require(set(members+g["operator_evidence"]+g.get("number_evidence",[]))<=proofs,"Missing graph evidence")
            for i,sid in enumerate(members):
                edges=[x for x in preview["graph"]["edges"] if x["from_node_id"]==nodes[aid] and
                       x["relation_type"]=="REQUIRES_CONDITION" and sid in x["evidence_ids"]]
                require(len(edges)==1 and edges[0]["attributes"]["logic_path"]==[g["logic"],gid,str(i)],
                        "Duplicated or missing group edge")
    require(preview["condition_formulas"].keys()<=nodes.keys(),"Held formula")
    for aid,formula in preview["condition_formulas"].items():
        plain={p["evidence_id"] for p in formula["parts"] if "role_id" in p}
        actual={sid for x in preview["graph"]["edges"] if x["from_node_id"]==nodes[aid] and
                x["relation_type"]=="REQUIRES_CONDITION" and x["attributes"]["logic_path"][0]=="literal"
                for sid in x["evidence_ids"]}
        require(actual==plain,"Flat condition coverage mismatch")


def regression(name,panel,labels):
    plan=[(s["job"],s["sample_id"]) for s in panel["samples"]]
    base=read(name+"-事件证据")
    result=scope.normalize(plan,base)
    preview=scope.preview(plan,result)
    verify(result,preview)
    rows,stats={},{}
    for key,bundle in (("before",base),("after",result)):
        for prefix in ("","supported_"):
            tag=prefix+key
            rows[tag]=score.evaluate(labels,bundle,bool(prefix))
            stats[tag]=score.summary(rows[tag])
        ids=(preview if key=="after" else read(name+"-候选子图"))["action_nodes"]
        admitted=[f for f in bundle["facts"] if f.get("action",{}).get("action_id") in ids]
        require(len(admitted)==len(ids),"Unexpected graph membership")
        rows["admitted_"+key]=score.evaluate(labels,dict(bundle,facts=admitted))
        stats["admitted_"+key]=score.summary(rows["admitted_"+key])
    for x,y in zip(rows["before"],rows["after"],strict=True):
        require(x["sample_id"]==y["sample_id"] and prev.prior.score.units(x["predicted"])["action"]==
                prev.prior.score.units(y["predicted"])["action"],"Changed action")
    previous=read("回归统计")[name]
    for k in ("","supported_","admitted_"):
        require(stats[k+"before"]==previous[k+"after"],"Baseline drift")
        stats[k+"relations"]=prev.changes(rows[k+"before"],rows[k+"after"])
    changes=result["scope_changes"]
    groups=[g for g in result["groups"].values() if g["axis"]=="conditions" and "origin" in g]
    stats.update(samples=len(plan),actions_in_preview=len(preview["action_nodes"]),
                 before_preview=previous["actions_in_preview"],
                 rules=dict(Counter(c["rule"] for c in changes)),
                 changed_samples=sorted({c["sample_id"] for c in changes}),
                 group_links=sum(len(g["members"]) for g in groups),
                 admitted_groups=sum(g["group_id"] in preview["groups"] for g in groups),
                 resolved=[f["sample_id"] for f in result["facts"] if f.get("resolved_scope_warnings")],
                 hashes={p.relative_to(v.p.ROOT).as_posix():v.p.sha(p.read_bytes()) for p in (
                     old.OUT/(name+"-事件证据.json"),old.OUT/(name+"-候选子图.json"),old.OUT/"回归统计.json",
                     v.LABELS if name=="G" else v.h.LABELS, v.PANEL if name=="G" else v.h.PANEL)})
    if name=="G":
        stats["probes"]=score.probes(labels,result,rows["after"])
    return result,preview,stats,rows


def scan():
    """Count visible structures only, without collecting unit text or emitting decisions."""
    with (v.p.DATA/"quality-2026-12-15/首轮人工核对.csv").open(encoding="utf-8-sig",newline="") as file:
        blocked={r["单元ID"] for r in csv.DictReader(file)}
    counts=Counter()
    with closing(sqlite3.connect(v.pp.DB.as_uri()+"?mode=ro",uri=True)) as db:
        for unit,t in db.execute("select unit_id,body_text from units order by unit_id"):
            if unit in blocked:
                counts["excluded_units"]+=1
                continue
            counts["units"]+=1
            if not lists.TRIGGER.search(t):
                continue
            counts["units_with_cue"]+=1
            hs=list(lists.headings(dict(start=0,end=len(t),text=t)))
            counts["units_with_heading"]+=bool(hs)
            counts["headings"]+=len(hs)
            for h in hs:
                counts[h["logic"]]+=1
                counts["numbered"]+=bool(h["items"])
                if h["logic"]!="unresolved":
                    counts["terms"]+=len(h["items"])
                    require(all(t[x["term"]["start"]:x["term"]["end"]]==x["term"]["text"]
                                for x in h["items"]),"Offset drift")
    return dict(counts)


def worksheet(bundles,details):
    lines=["# 附件 23　作用范围与条件组逐项核对","",
           "[正文](../23-跨句共享与条件组关联实现及回归.md)　·　[上轮核对](./22-动作与处置逐项核对.md)　·　"
           "[回归统计](../../../../data/caac/scope-v8/回归统计.json)","",
           "坐标按条文原文自 0 起算，左闭右开。动作可在证据包中保留，候选图只展示整组通过门槛的动作。",
           "角色变更按操作记录，同一次替换可能有排除和采用两行。条件组重建前后若成员一致，不重复记录替换。"]
    for name,(bundle,preview) in bundles.items():
        facts={scope.aid(f):f for f in bundle["facts"] if f.get("action")}
        def label(k):
            return old.text(scope.head(facts[k])) if k else "—"
        def state(k):
            return "候选图" if k in preview["action_nodes"] else "暂缓"
        lines.extend(["",f"## {name} 组条件结构"])
        for g in bundle["groups"].values():
            if g["axis"]!="conditions" or "member_evidence" not in g:
                continue
            for k in g["members"]:
                f=facts[k]
                formula=bundle["condition_formulas"][k]
                flat=[bundle["spans"][p["evidence_id"]]["quote"] for p in formula["parts"] if "role_id" in p]
                op="至少一项" if g["logic"]=="any" else "全部满足"
                lines.extend(["",f'### {f["sample_id"]}　{label(k)}　·　{state(k)}',"",
                              f'组内{op}，原文标记为“{"”、“".join(old.text(c) for c in g["connectors"])}”。'])
                if flat:
                    join="与组内结果同时成立" if formula["logic"]=="all" else "与组内结果的逻辑关系待确认"
                    lines.append(f'组外条件“{"”和“".join(flat)}”{join}。')
                lines.append("")
                for i,t in enumerate(g["alternatives"],1):
                    lines.append(f"{i}. {old.text(t)}")
        lines.extend(["",f"## {name} 组角色变化","",
                      "| 样本 | 动作 | 操作 | 角色 | 证据 | 来源动作 | 判断依据 | 去向 |",
                      "| --- | --- | --- | --- | --- | --- | --- | --- |"])
        for d in bundle["scope_changes"]:
            k=d["action_id"]
            op="采用" if d["op"]=="apply" else "排除"
            lines.append(f'| {d["sample_id"]} | {label(k)} | {op} | {d["role"]} | {old.text(d["term"])} | '
                         f'{label(d["from_action"])} | {scope.REASONS[d["rule"]]} | {state(k)} |')
        lines.extend(["",f"## {name} 组回归后仍有差异的角色","",
                      "| 样本 | 类型 | 动作 | 字段 | 证据 |","| --- | --- | --- | --- | --- |"])
        for r in details[name]["after"]:
            for key,title in (("missed","漏项"),("extra","多项")):
                for (_, (a,b,verb)),role,(c,d,word) in r["errors"]["relation"][key]:
                    lines.append(f'| {r["sample_id"]} | {title} | {verb} [{a},{b}) | {role} | {word} [{c},{d}) |')
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def main():
    reports,details,bundles={},{},{}
    counts=scan()
    for name,source,labels in (("G",v.PANEL,v.LABELS),("H",v.h.PANEL,v.h.LABELS)):
        result,preview,stats,rows=regression(name,prev.read(source),prev.read(labels))
        reports[name],details[name],bundles[name]=stats,rows,(result,preview)
        print(name,stats["after"]["relation"],stats["relations"],stats["actions_in_preview"])
    OUT.mkdir(exist_ok=True)
    for name,(result,preview) in bundles.items():
        for suffix,obj in (("作用范围证据",result),("候选子图",preview),("评分差异",details[name])):
            prev.run.batch.write_json(OUT/(name+"-"+suffix+".json"),obj)
    prev.run.batch.write_json(OUT/"回归统计.json",reports)
    prev.run.batch.write_json(OUT/"清单结构扫描.json",counts)
    print(counts)
    worksheet(bundles,details)


if __name__=="__main__":
    main()
