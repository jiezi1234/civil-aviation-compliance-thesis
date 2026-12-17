"""Three-panel offline regression. Evaluation references are never passed to the engine."""
from collections import Counter
from copy import deepcopy
import json

import caac_main_actions as engine
import caac_scope_eval as old
import caac_third_eval as third
import caac_validation_report as view

p,v,score,require=old.v.p,old.v,old.score,old.require
OUT=p.DATA/engine.VERSION
SHEET=p.KG/"25-条文结构与主动作逐项核对.md"


def load(name):
    if name=="N":
        panel,labels=third.v.PANEL,third.v.LABELS
        path=third.v.OUT/"作用范围证据.json"
        graph=third.v.OUT/"候选子图.json"
    else:
        source={"G":v,"H":v.h}[name]
        panel,labels=source.PANEL,source.LABELS
        path=old.OUT/(name+"-作用范围证据.json")
        graph=old.OUT/(name+"-候选子图.json")
    hashes={f.relative_to(p.ROOT).as_posix():p.sha(f.read_bytes()) for f in (panel,labels,path,graph)}
    plan=[(s["job"],s["sample_id"]) for s in old.prev.read(panel)["samples"]]
    return plan,old.prev.read(path),old.prev.read(graph),old.prev.read(labels),hashes


def verify(data,preview):
    old.verify(data,preview)
    acts={engine.aid(f):f for f in data["facts"] if f.get("action")}
    removed={engine.aid(row["fact"]) for row in data["structural_context"]}
    require(not removed & (acts.keys()|preview["action_nodes"].keys()),"Embedded predicate admitted")
    require(set(data["condition_formulas"])<=acts.keys(),"Orphan formula")
    require(all(d["action_id"] in acts for d in data["role_groups"]),"Orphan role group")
    for d in data["role_decisions"]:
        if d.get("from_action"):
            require(d["from_action"] in acts,"Detached source")
    for d in data["structure_changes"]:
        span=data["spans"][d["evidence_id"]]
        a=d["action_id"]
        require(a in removed or a in acts,"Structure without action")
        if d["op"]=="embedded":
            require(a in removed and d["parents"],"Unattached context")
        elif a in acts:
            f=acts[a]
            require(span["unit_id"]==f["unit_id"] and d["evidence_id"] in f["evidence_ids"],"Foreign support")
            if d["op"]=="add":
                require(f["status"]=="hold" and a not in preview["action_nodes"],"Unreviewed addition")
    for f in acts.values():
        if engine.head(f)["text"].startswith("不") and f["action"]["threshold"]:
            op=engine.head(f)["text"][1:]
            if op in engine.sc.COMPARE:
                require(f["action"]["threshold"]["operator"]==engine.sc.COMPARE[op][1],"Incorrect polarity")


def admitted(bundle,g):
    return dict(bundle,facts=[f for f in bundle["facts"] if f.get("action",{}).get("action_id") in g["action_nodes"]])


def evaluate(name):
    plan,base,prior_graph,labs,hashes=load(name)
    snapshot=deepcopy(base)
    result=engine.normalize(plan,base)
    require(snapshot==base,"Mutated prior bundle")
    preview=engine.preview(plan,result)
    verify(result,preview)
    rows,stats,checks={},{},{}
    for key,bundle,g in (("before",base,prior_graph),("after",result,preview)):
        for prefix,subset in (("",bundle),("admitted_",admitted(bundle,g))):
            stage=prefix+key
            rows[stage]=score.evaluate(labs,subset)
            stats[stage]=score.summary(rows[stage])
            if name=="N":
                checks[stage]=third.probes(labs,rows[stage],bundle,g["action_nodes"] if prefix else None)
        stats[key+"_nodes"]=len(g["action_nodes"])
    if name=="N":
        baseline=old.prev.read(third.v.OUT/"独立评估统计.json")
        for k,h in (("before","scope"),("admitted_before","admitted")):
            require(stats[k]==baseline["stats"][h] and checks[k]==baseline["probes"][h],"Independent baseline drift")
    else:
        baseline=old.prev.read(old.OUT/"回归统计.json")[name]
        for prefix in ("","admitted_"):
            require(stats[prefix+"before"]==baseline[prefix+"after"],"Regression baseline drift")
    for field in ("action","relation","complete"):
        require(len({stats[k][field]["tp"]+stats[k][field]["fn"] for k in rows})==1,"Denominator drift")
    stats.update(probes=checks,samples=len(plan),hashes=hashes,
                 role_delta=old.prev.changes(rows["before"],rows["after"]),
                 admitted_delta=old.prev.changes(rows["admitted_before"],rows["admitted_after"]),
                 changes=dict(Counter(c["op"] for c in result["structure_changes"])),
                 rules=dict(Counter(c["rule"] for c in result["structure_changes"])),
                 changed_samples=sorted({c["sample_id"] for c in result["structure_changes"]}))
    return result,preview,rows,stats


def sheet(results):
    lines=["# 附件 25　条文结构与主动作逐项核对","",
           "[正文](../25-条文结构理解与主动作识别实现及回归.md)　·　[第三轮原文与标注](./24-第三轮逐条对照.md)　·　"
           "[回归统计](../../../../data/caac/structure-v10/回归统计.json)","",
           "位置按正文自 0 起算，左闭右开。入图指进入待复核候选图。降为上下文的动作保留原文和旧角色。"]
    for tag,(bundle,graph,rows,stats) in results.items():
        lines.extend(["",f"## {tag} 组结构判断","",
                      "| 样本 | 结构 | 逻辑 | 分项数 | 总领句 |","| --- | --- | --- | ---: | --- |"])
        by_job={f["job_id"]:f["sample_id"] for f in bundle["facts"]}
        kinds=dict(conditions="触发条件",duties="职责或措施",content="内容",uncertain="清单结构不完整",unknown="未判定")
        for job,segs in bundle["structures"].items():
            for seg in segs.values():
                for fr in seg["frames"]:
                    lines.append(f'| {by_job.get(job,job)} | {kinds[fr["kind"]]} | '
                                 f'{fr["logic"] if fr["kind"]=="conditions" else "—"} | {len(fr["items"])} | '
                                 f'{old.old.text(fr["heading"])} |')
        lines.extend(["",f"### {tag} 组逐项处理",""])
        actions=dict(add="补出",replace="校正",embedded="作为上下文",bind="关联条件")
        if not bundle["structure_changes"]:
            lines.append("原有动作和组关系未改动。")
        else:
            lines.extend(["| 样本 | 处理 | 旧动作 | 目标片段 | 原因 | 去向 |","| --- | --- | --- | --- | --- | --- |"])
        for c in bundle["structure_changes"]:
            before=old.old.text(c["previous"]["focus"]) if c["previous"] else "—"
            dest="上下文" if c["op"]=="embedded" else ("入图" if c["action_id"] in graph["action_nodes"] else "暂缓")
            lines.append(f'| {c["sample_id"]} | {actions[c["op"]]} | {before} | {old.old.text(c["focus"])} | '
                         f'{engine.REASONS[c["rule"]]} | {dest} |')
        if tag=="N":
            lines.extend(["","### N 组逐条对照","",
                          "分数列按命中、误报、漏项顺序记录。","",
                          "| 样本 | 旧动作 | 新动作 | 角色关系 | 严格匹配的完整事件数 | 入图后完整事件数 |",
                          "| --- | --- | --- | --- | ---: | ---: |"])
            for i,r in enumerate(rows["after"]):
                def counts(metric):
                    return "/".join(str(metric[t]) for t in ("tp","fp","fn"))
                lines.append(f'| {r["sample_id"]} | {counts(rows["before"][i]["scores"]["action"])} | '
                             f'{counts(r["scores"]["action"])} | {counts(r["scores"]["relation"])} | '
                             f'{r["scores"]["complete"]["tp"]} | {rows["admitted_after"][i]["scores"]["complete"]["tp"]} |')
            lines.extend(["","### N 组原定专项检查","",
                          "| 样本 | 检查 | 原结果 | 本轮 | 仅入图 |","| --- | --- | --- | --- | --- |"])
            for i,d in enumerate(stats["probes"]["after"]):
                values=["通过" if stats["probes"][k][i]["passed"] else "未通过" for k in ("before","after","admitted_after")]
                lines.append(f'| {d["sample"]} | {d["desc"]} | '+" | ".join(values)+" |")
        lines.extend(["",f"### {tag} 组仍有差异的动作",""])
        for r in rows["after"]:
            for k,label in (("missed","漏项"),("extra","多项")):
                for kind,term in r["errors"]["action"][k]:
                    lines.append(f'- {r["sample_id"]}　{label}　{kind}　{view.show(term)}')
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def main():
    results={k:evaluate(k) for k in "NGH"}
    OUT.mkdir(exist_ok=True)
    write=old.prev.run.batch.write_json
    for name,(bundle,graph,rows,stats) in results.items():
        for key,obj in (("结构证据",bundle),("候选子图",graph),("评分差异",rows)):
            write(OUT/(name+"-"+key+".json"),obj)
        print(name,stats["after"]["action"],stats["after"]["relation"],stats["role_delta"])
    write(OUT/"回归统计.json",{k:r[3] for k,r in results.items()})
    sheet(results)


if __name__=="__main__":
    main()
