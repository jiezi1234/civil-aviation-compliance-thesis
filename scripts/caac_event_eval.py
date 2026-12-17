"""Offline two-panel regression of reviewed action and consequence candidates."""
from collections import Counter
import caac_event_links as event
import caac_recheck_eval as prev

v,score=prev.v,prev.scoring
OUT=v.p.DATA/event.VERSION
SHEET=v.p.KG/"22-动作与处置逐项核对.md"
REASONS=dict(explicit_prohibition="禁止性要求",fine_head="罚款施加动词",governing_verb="动宾边界",
             compound="文书复合动作",coordinated_duty="并列义务",permission="明示许可",
             independent_limit="独立比较约束",repeated_predicate="同词位置消歧",parallel_sanction="并列处置")


def read(name):
    return prev.read(prev.OUT/(name+".json"))


def verify(data,preview):
    check=v.h.require
    acts={f["action"]["action_id"]:f for f in data["facts"] if "action" in f}
    facts={f["fact_id"]:f for f in data["facts"]}
    spans=data["spans"]
    check(len(facts)==len(data["facts"]),"Duplicate fact identifier")
    for a,f in acts.items():
        d=f["action"]
        check(f["fact"]["focus"]==d["focus"]["text"]==d["action_text"],"Inconsistent action")
        check(all(a in data["groups"][k]["members"] for k in d["group_ids"]),"Unlinked action group")
        check(set(f["evidence_ids"])<=spans.keys(),"Unknown evidence")
        check(any(spans[k]["quote"]==d["focus"]["text"] and
                  spans[k]["start_offset"]==d["focus"]["start"] for k in f["evidence_ids"]),"Missing verb proof")
    for gid,g in data["groups"].items():
        check(all(gid in acts[k]["action"]["group_ids"] for k in g["members"]),"Orphan group")
    for d in data["role_decisions"]:
        f=acts[d["action_id"]]
        check(d["fact_id"]==f["fact_id"] and d["evidence_id"] in spans,"Wrong role endpoint")
        if d["status"]=="applies":
            check(d["role_id"] in f["role_ids"],"Dangling role")
    for d in data["consequences"]:
        f=acts[d["action_id"]]
        check(f["fact"]["kind"]=="后果" and f["fact_id"]==d["fact_id"],"Wrong consequence")
        check(set(d["evidence_ids"])<=set(f["evidence_ids"]),"Unproven consequence")
    graph=preview["graph"]
    nodes={n["node_id"] for n in graph["nodes"]}
    evidence={n["evidence_id"] for n in graph["evidence"]}
    check(all(x["from_node_id"] in nodes and x["to_node_id"] in nodes and set(x["evidence_ids"])<=evidence
              for x in graph["edges"]),"Invalid graph")
    check(all(acts[k]["status"] in ("direct","multi") for k in preview["action_nodes"]),"Held graph action")
    check(all(d["action_id"] in preview["action_nodes"] and set(d["evidence_ids"])<=evidence
              for d in preview["consequences"]),"Missing graph provenance")


def regression(name,panel,labels):
    plan=[(s["job"],s["sample_id"]) for s in panel["samples"]]
    base=read(name+"-角色证据")
    result=event.normalize(plan,base)
    preview=event.preview(plan,result)
    verify(result,preview)
    rows,stats={},{}
    for key,bundle in (("before",base),("after",result)):
        for prefix in ("","supported_"):
            tag=prefix+key
            rows[tag]=score.evaluate(labels,bundle,bool(prefix))
            stats[tag]=score.summary(rows[tag])
        # Score the same six role fields on actions admitted as a complete group.
        # This does not imply all six fields have a graph relation in the schema.
        ids=(preview if key=="after" else read(name+"-候选子图"))["action_nodes"]
        admitted=[f for f in bundle["facts"] if f.get("action",{}).get("action_id") in ids]
        v.h.require(len(admitted)==len(ids),"Unexpected graph membership")
        rows["admitted_"+key]=score.evaluate(labels,dict(bundle,facts=admitted))
        stats["admitted_"+key]=score.summary(rows["admitted_"+key])
    previous=read("回归统计")[name]
    for k in ("","supported_"):
        v.h.require(stats[k+"before"]==previous[k+"after"],"Baseline drift")
        stats[k+"relations"]=prev.changes(rows[k+"before"],rows[k+"after"])
    stats.update(samples=len(plan),actions_in_preview=len(preview["action_nodes"]),
                 before_preview=previous["actions_in_preview"],
                 changes=dict(Counter(d["reason"] for d in result["event_changes"])),
                 embedded=len(result["embedded"]),
                 consequences=dict(Counter(d["category"] for d in result["consequences"])),
                 reviewed_amounts=sum(d.get("fine",{}).get("status")=="parsed" for d in result["consequences"]),
                 in_preview=len(preview["consequences"]),
                 hashes={str(p.relative_to(v.p.ROOT).as_posix()):v.p.sha(p.read_bytes()) for p in (
                     prev.OUT/(name+"-角色证据.json"), v.LABELS if name=="G" else v.h.LABELS,
                     v.PANEL if name=="G" else v.h.PANEL)})
    if name=="G":
        stats["probes"]=score.probes(labels,result,rows["after"])
    return result,preview,stats,rows


def text(span):
    if not span:
        return "—"
    return f'{span["text"]} [{span["start"]},{span["end"]})'


def worksheet(bundles,details):
    lines=["# 附件 22　动作与处置逐项核对","",
           "[正文](../22-复杂动作边界与处罚事件识别实现及回归.md)　·　[第 20 篇原文](./20-独立验证逐条对照.md)　·　"
           "[回归统计](../../../../data/caac/events-v7/回归统计.json)","",
           "坐标按条文原文从零计数，左闭右开。新补的动作没有旧坐标。全部为抽取候选，金额和适用条件应回查原文。"]
    for name,bundle in bundles.items():
        facts={f["fact_id"]:f for f in bundle["facts"]}
        lines.extend(["",f"## {name} 组动作变化","",
                      "| 样本 | 原动作 | 调整依据 | 新动作 | 所属分句 | 状态 |","| --- | --- | --- | --- | --- | --- |"])
        for d in bundle["event_changes"]:
            f=facts[d["fact_id"]]
            prior=text(d["old_focus"]) if d["old_focus"] else ("原位置未核验" if d["old_kind"] else "新增")
            lines.append(f'| {d["sample_id"]} | {d["old_kind"] or ""} {prior} | {REASONS[d["reason"]]} | '
                         f'{d["kind"]} {text(d["focus"])} | {f["action"]["clause"]["text"]} | {f["status"]} |')
        if not bundle["event_changes"]:
            lines.append("| — | — | 无动作变动 | — | — | — |")
        lines.extend(["",f"### {name} 组后果候选","",
                      "“后果”沿用原抽取类别，包含处罚及其他结果。金额保留原文并另列换算值，空端点表示没有提取到对应界限。"
                      "direct、multi、hold 分别表示直接证据、多片段证据和暂缓。","",
                      "| 样本 | 动作 | 类别 | 命令内容、对象或金额 | 数值下界 / 上界 | 状态及原因 |",
                      "| --- | --- | --- | --- | --- | --- |"])
        for d in bundle["consequences"]:
            f=facts[d["fact_id"]]
            money=d.get("fine",{})
            bound=f'{money.get("lower") or "—"} / {money.get("upper") or "—"} {money.get("unit","")}' if money else "—"
            lines.append(f'| {d["sample_id"]} | {text(d["head"])} | {d["category"]} | '
                         f'{text(money.get("amount") or d.get("content") or d.get("object"))} | {bound} | {d["status"]} '
                         f'{"、".join(f["remaining"])} |')
        lines.extend(["","### 动作仍不匹配的项目",""])
        for r in details[name]["after"]:
            for k,title in (("missed","漏项"),("extra","多项")):
                for kind,(a,b,verb) in r["errors"]["action"][k]:
                    lines.append(f'- {r["sample_id"]}　{title}　{kind} · {verb} [{a},{b})')
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def main():
    reports,details,bundles={},{},{}
    OUT.mkdir(exist_ok=True)
    for name,source,labels in (("G",v.PANEL,v.LABELS),("H",v.h.PANEL,v.h.LABELS)):
        result,preview,stats,rows=regression(name,prev.read(source),prev.read(labels))
        reports[name],details[name],bundles[name]=stats,rows,result
        for suffix,obj in (("事件证据",result),("候选子图",preview),("评分差异",rows)):
            prev.run.batch.write_json(OUT/(name+"-"+suffix+".json"),obj)
        print(name,stats["after"]["action"],stats["after"]["relation"],stats["relations"])
    prev.run.batch.write_json(OUT/"回归统计.json",reports)
    worksheet(bundles,details)


if __name__=="__main__":
    main()
