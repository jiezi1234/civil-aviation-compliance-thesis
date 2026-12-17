"""Offline replay of both regression panels, with labels kept outside the role engine."""
import asyncio
from collections import Counter
import json

import caac_role_recheck as engine
import caac_role_eval as prior
import caac_validation_eval as scoring
import caac_validation_report as report

v,run,links = scoring.v,prior.run,prior.links
OUT = v.p.DATA/"roles-v6"
SHEET = v.p.KG/"21-角色复核逐项对照.md"
RULES = dict(local_subject="同句重定位主体", explicit_continuation="相邻句延续条件",
             numbered_duty="列举总领责任", sanction_continuation="连续处置分支",
             explicit_addressee="明确接收结构", explicit_urgency="紧迫时间",
             necessity_condition="按需触发条件")


def read(path):
    return json.loads(path.read_bytes())


def edge(row,fact):
    a = fact["action"]["focus"]
    return (row["sample_id"],fact["fact"]["kind"],(a["start"],a["end"],a["text"]),
            prior.scope.FIELDS[row["role"]],(row["start"],row["end"],row["text"]))


def changes(old,new):
    m,n = (prior.errors(rows,"missed") for rows in (old,new))
    x,y = (prior.errors(rows,"extra") for rows in (old,new))
    return dict(gained=sum((m-n).values()),lost=sum((n-m).values()),
                introduced=sum((y-x).values()),removed=sum((x-y).values()))


def compare(plan,base,records,labels,baseline):
    frozen = links.build(plan,base,records)
    revised = engine.build(plan,base,records)
    old = scoring.evaluate(labels,frozen)
    new = scoring.evaluate(labels,revised)
    supported_old = scoring.evaluate(labels,frozen,True)
    supported_new = scoring.evaluate(labels,revised,True)
    for k in ("action","relation","complete",*prior.score.ROLES):
        v.h.require(scoring.summary(old)[k]==baseline[k],"Frozen baseline mismatch: "+k)
    for x,y in zip(old,new,strict=True):
        v.h.require(x["sample_id"]==y["sample_id"] and
                    prior.score.units(x["predicted"])["action"]==prior.score.units(y["predicted"])["action"],
                    "Different actions")
    draft = links.preview(plan,revised)
    initial = links.preview(plan,frozen)
    v.h.require(set(draft["action_nodes"])==set(initial["action_nodes"]),"Graph eligibility changed")
    metrics = dict(before=scoring.summary(old),after=scoring.summary(new),changes=changes(old,new),
                   supported_before=scoring.summary(supported_old),supported_after=scoring.summary(supported_new),
                   supported_changes=changes(supported_old,supported_new),
                   actions_in_preview=len(draft["action_nodes"]),samples=len(old),
                   decisions_before=dict(Counter(d["status"] for d in frozen["role_decisions"])),
                   decisions_after=dict(Counter(d["status"] for d in revised["role_decisions"])))
    details = dict(before=old,after=new,supported_before=supported_old,supported_after=supported_new)
    return revised,draft,metrics,details


def audit(revised,draft,details,lost):
    old,new = details["before"],details["after"]
    gained = prior.errors(old,"missed")-prior.errors(new,"missed")
    added = prior.errors(new,"extra")-prior.errors(old,"extra")
    facts = {f["fact_id"]:f for f in revised["facts"]}
    out = []
    for d in revised["role_decisions"]:
        if "recheck" not in d:
            continue
        f = facts[d["fact_id"]]
        before = d["recheck"]["previous"]
        k = edge(d,f)
        hit = gained[k]>0
        if hit:
            gained[k]-=1
        elif added[k]>0:
            added[k]-=1
        else:
            raise ValueError("Change without score trace")
        out.append(dict(sample=d["sample_id"],action=k[1:3],role=d["role"],text=k[-1],
                        previous=before,reason=d["reason"],hit=hit,restored=hit and lost[k]>0,
                        visible=d["action_id"] in draft["action_nodes"],status=f["status"],
                        evidence_id=d["evidence_id"],context_id=d["recheck"]["evidence_id"]))
    v.h.require(not sum(gained.values()) and not sum(added.values()),"Unexplained gains")
    return out


def worksheet(summary,events):
    lines=["# 附件 21　角色复核逐项对照","",
           "[正文](../21-角色校核与召回率平衡实现及回归.md)　·　[对照原文](./20-独立验证逐条对照.md)　·　"
           "[复核证据](../../../../data/caac/roles-v6/G-角色证据.json)　·　"
           "[回归统计](../../../../data/caac/roles-v6/回归统计.json)","",
           "坐标为条文正文中的 Unicode 字符区间，从零开始，右端不含。"
           "“找回”表示第 20 篇模型阶段命中、程序校核后丢失、此次恢复。"
           "“新增”表示其他新增的严格匹配。预览只指候选子图。","",
           "| 回归集 | 口径 | 关系命中变化 | 多项变化 | 漏项变化 | 关系 F1 | 完整事件 F1 |",
           "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for name,s in summary.items():
        for prefix,title in (("","全部"),("supported_","通过证据校核")):
            b,a = s[prefix+"before"],s[prefix+"after"]
            cells = [name,title]+[str(b["relation"][k])+" → "+str(a["relation"][k]) for k in ("tp","fp","fn")]
            cells += [report.pct(b[k]["f1"])+" → "+report.pct(a[k]["f1"]) for k in ("relation","complete")]
            lines.append("| "+" | ".join(cells)+" |")
    for name,events_in_panel in events.items():
        lines.extend(["",f"## {name} 组的变动",""])
        if not events_in_panel:
            lines.append("本组没有关系变化。")
            continue
        lines.extend(["| 样本 | 动作及位置 | 角色与片段 | 旧判定 | 复核依据 | 对照结果 | 进入预览 |",
                      "| --- | --- | --- | --- | --- | --- | --- |"])
        for event in events_in_panel:
            old=event["previous"]
            result=("找回" if event["restored"] else "新增") if event["hit"] else "多项"
            why=report.REASONS.get(old["reason"],old["reason"])
            if old["start"]!=event["text"][0]:
                why+=f'，原位置 [{old["start"]},{old["end"]})'
            lines.append(f'| {event["sample"]} | {report.anchor(event["action"])} | '
                         f'{event["role"]} · {report.show(event["text"])} | {why} | {RULES[event["reason"]]} | '
                         f'{result} | {"是" if event["visible"] else "否"} |')
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))

async def main():
    # Read-only ledger replay. Do not accept an API key or expose a live switch.
    hp,hbase,hr,_ = await run.run()
    gp,gbase,_,gr,_ = await scoring.run.run()
    glabels = read(v.LABELS)
    old = read(v.OUT/"独立评估统计.json")
    cases = {
        "H":(hp,hbase,hr,read(v.h.LABELS),read(run.OUT/"回归统计.json")["after"]["all"]["scores"]),
        "G":(gp,gbase,gr,glabels,old["after"])}
    summary,events,files = {},{},{}
    for name,case in cases.items():
        revised,draft,s,diffs = compare(*case)
        lost=Counter()
        if name=="G":
            ref=read(v.OUT/"评分差异.json")
            v.h.require(json.loads(json.dumps(diffs["before"]))==ref["after"],"Validation snapshot mismatch")
            _,_,lost=report.stage_diagnostic(read(v.PANEL)["samples"],glabels["samples"],ref)
            s["previous_losses"]=sum(lost.values())
            s["probes"]=scoring.probes(glabels,revised,diffs["after"])
        events[name]=audit(revised,draft,diffs,lost)
        s["restored"]=sum(row["restored"] for row in events[name])
        s["rules"]=dict(Counter(row["reason"] for row in events[name]))
        s["visible_changes"]=sum(row["visible"] for row in events[name])
        summary[name]=s
        for suffix,data in (("角色证据",revised),("候选子图",draft),("评分差异",diffs)):
            files[name+"-"+suffix]=data
        print(name,s["changes"],s["after"]["relation"],s["supported_after"]["relation"])
    OUT.mkdir(exist_ok=True)
    for name,obj in dict(files,回归统计=summary,逐项变动=events).items():
        run.batch.write_json(OUT/(name+".json"),obj)
    worksheet(summary,events)


if __name__=="__main__":
    asyncio.run(main())
