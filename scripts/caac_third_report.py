"""Offline supplementary diagnostics and editable source for the third panel."""
from collections import Counter,defaultdict
from html import escape
import json
import caac_validation_report as old
import caac_third_eval as ev

v=ev.v
SHEET=v.p.KG/"24-第三轮逐条对照.md"
FIG=v.p.KG.parent/"图源"/"24-01-独立样本分阶段表现.svg"
STAGES=dict(initial="初始动作",roles="旧版角色",recheck="角色复核",events="事件规范化",scope="作用范围",admitted="入图动作")


def read(name):
    return json.loads((v.OUT/(name+".json")).read_bytes())


def diagnostics(rows,report,bundle,graph):
    summaries={}
    for key,items in report["probes"].items():
        counts=defaultdict(Counter)
        for item in items:
            test=item["test"]
            tag=(test+"_"+item["role"] if test=="field" else test)
            counts[tag].update(passed=int(item["passed"]),probes=1)
            for d in item["details"]:
                counts[tag].update(expected_actions=1,matched_heads=int(d["found"]),bound_terms=d["covered"],
                                   expected_terms=d["total"],exact_actions=int(d["passed"]))
        summaries[key]={k:dict(c) for k,c in counts.items()}
    partition=Counter(k for r in rows["scope"] for k in old.diagnose(r))
    ev.require(sum(partition.values())==report["stats"]["scope"]["relation"]["fn"],"Bad partition")
    observed=Counter()
    reasons=Counter()
    for f in bundle["facts"]:
        if f["fact"]["kind"] not in ("要求","后果"):
            continue
        if f.get("action",{}).get("action_id") in graph["action_nodes"]:
            observed["admitted"]+=1
        elif not f.get("action"):
            observed["unlocated"]+=1
        elif f["status"]=="hold":
            observed["held"]+=1
        else:
            observed["other"]+=1
        reasons.update(f["remaining"])
    matched=Counter()
    for before,after in zip(rows["roles"],rows["scope"],strict=True):
        a=before["scores"]["relation"]["f1"]
        b=after["scores"]["relation"]["f1"]
        tag="无分母" if a is None or b is None else "升" if b>a else "降" if a>b else "平"
        matched[tag]+=1
    # Descriptive only. Never remove these samples from the frozen scores.
    sensitivity={r["sample_id"]:ev.score.summary([x for x in rows["scope"]
                 if x["sample_id"]!=r["sample_id"]])["relation"] for r in rows["scope"]}
    return dict(probes=summaries,leave_one_out=sensitivity,missed=dict(partition),preview=dict(observed),holds=dict(reasons),
                by_document=dict(matched),changed_ids=sorted({d["sample_id"] for d in bundle["scope_changes"]}))


def show_event(event):
    roles=[]
    for field in ev.score.score.ROLES:
        if event[field]:
            roles.append(old.NAMES[field]+" · "+"、".join(old.show(x) for x in event[field]))
    return " / ".join(roles) or "无六类角色"


def worksheet(panel,labels,rows,report,bundle,graph,info):
    lines=["# 附件 24　第三轮独立样本逐条对照","",
           "[正文](../24-第三轮独立样本验证与泛化能力评估.md)　·　[冻结参考](./24-第三轮参考预标注.json)　·　"
           "[逐阶段评分](../../../../data/caac/independent-v9/分阶段评分.json)　·　"
           "[候选图](../../../../data/caac/independent-v9/候选子图.json)","",
           "以原文 Unicode 字符自 0 起算，区间左闭右开。所有参考均为模型运行前的助手预标注，未经过专家复标。"
           "抽样组来自关键词，逐条判定见标注说明。暂缓及未定位动作仍计入全候选评分。","",
           "## 预设专项检查","",
           "整组通过要求指定动作全部正确。字段检查还要求相应字段的位置和数量完全一致。"
           "条件组同时要求逻辑、顺序和成员关系均正确。每格为该阶段的整项判定。","",
           "| 样本 | 检查 | 旧版角色 | 事件规范化 | 作用范围 | 入图动作 |","| --- | --- | --- | --- | --- | --- |"]
    for i,item in enumerate(report["probes"]["scope"]):
        status=["通过" if report["probes"][k][i]["passed"] else "未通过" for k in ("roles","events","scope","admitted")]
        lines.append(f'| {item["sample"]} | {item["desc"]} | '+" | ".join(status)+" |")
    lines.extend(["","## 组内成员与动作的对应","",
                  "每个动作单独统计。命中成员数只计算同一动作上区间匹配的条件。整组正确还须验证组内结构。","",
                  "| 样本 | 目标动作 | 逻辑 | 动作已定位 | 命中成员 | 组结构与成员均正确 |",
                  "| --- | --- | --- | --- | ---: | --- |"])
    refs={s["sample_id"]:s for s in labels["samples"]}
    for item in report["probes"]["scope"]:
        if item["test"]!="group":
            continue
        for idx,d in zip(item["indices"],item["details"],strict=True):
            e=refs[item["sample"]]["reference"][idx]
            lines.append(f'| {item["sample"]} | {old.show(e["focus"])} | {item["logic"]} | '
                         f'{"是" if d["found"] else "否"} | {d["covered"]}/{d["total"]} | '
                         f'{"是" if d["passed"] else "否"} |')
    lines.extend(["","## 六类角色的漏项分布","",
                  "每条漏项只归到首个符合的类别。同文异位也包括原文相同但未唯一定位。区间重叠只比较同一动作的同类角色。"
                  "其他动作有同一角色指字段与位置均相同。这些现象不能单独确定错误原因。","",
                  "| "+" | ".join(old.BUCKETS)+" |","|"+" ---: |"*len(old.BUCKETS),
                  "| "+" | ".join(str(info["missed"].get(k,0)) for k in old.BUCKETS)+" |"])
    for i,s in enumerate(panel["samples"]):
        sid=s["sample_id"]
        seg=s["job"]["targets"][0]
        ref=refs[sid]
        after=rows["scope"][i]
        lines.extend(["",f'## {sid}　{s["group"]}　·　{s["section"]}',"",
                      f'[{seg["title"]}]({s["url"]})　·　原始单元 `{seg["unit_id"]}`',"",
                      *["> "+t for t in seg["text"].splitlines()],"",ref["note"],"",
                      "| 阶段 | 动作命中 | 角色命中 | 角色多项 | 角色漏项 | 完整事件命中 |",
                      "| --- | ---: | ---: | ---: | ---: | ---: |"])
        for k,name in STAGES.items():
            metrics=rows[k][i]["scores"]
            role=metrics["relation"]
            lines.append(f'| {name} | {metrics["action"]["tp"]} | {role["tp"]} | {role["fp"]} | {role["fn"]} | {metrics["complete"]["tp"]} |')
        lines.extend(["","| 来源 | 动作与区间 | 各角色的原文与区间 |","| --- | --- | --- |"])
        for name,events in (("参考",ref["reference"]),("预测",after["predicted"])):
            for e in events:
                lines.append(f'| {name} | {old.anchor((e["kind"],e["focus"]))} | {show_event(e)} |')
        lines.append("")
        for key,kind in (("missed","漏项"),("extra","多项")):
            for event in after["errors"]["action"][key]:
                lines.append(f'- 动作{kind}　{old.anchor(event)}')
            for a,r,t in after["errors"]["relation"][key]:
                lines.append(f'- 角色{kind}　{old.anchor(a)}　{old.NAMES[r]}　{old.show(t)}')
        names=[]
        for f in bundle["facts"]:
            if f["sample_id"]!=sid or f["fact"]["kind"] not in ("要求","后果"):
                continue
            state="入图" if f.get("action",{}).get("action_id") in graph["action_nodes"] else "暂缓"
            reason="、".join(f["remaining"])
            names.append(f["fact"]["focus"]+"（"+state+("，"+reason if reason else "")+"）")
        lines.extend(["","候选图处理　"+(" / ".join(names) or "无动作候选")])
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def figure(report):
    """Generate a fully editable SVG. All values use the exact-match, fixed-denominator micro scores."""
    parts=['<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="716" viewBox="0 0 1120 716">',
           '<rect width="1120" height="716" fill="#ffffff"/>',
           '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#163850">']
    def label(x,y,value,size=16,weight=400,fill="#163850",anchor="start"):
        parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}">{escape(value)}</text>')
    label(40,52,"第三轮独立验证    |    各阶段严格匹配 F1",27,700)
    label(40,86,"24 份新文件    ·    79 个参考动作    ·    197 条参考角色关系",17,400,"#536b7b")
    fields=[("action","动作","#284e79"),("relation","角色关系","#138578"),("complete","完整事件","#c27131")]
    for i,(_,title,color) in enumerate(fields):
        x=660+135*i
        parts.append(f'<rect x="{x}" y="40" width="17" height="17" fill="{color}" rx="3"/>')
        label(x+26,55,title,16,600)
    for i in range(6):
        y=560-i*84
        parts.append(f'<line x1="90" y1="{y}" x2="1080" y2="{y}" stroke="#d5e1e9" stroke-width="1"/>')
        label(76,y+5,str(i*20)+"%",15,400,"#576e7d","end")
    for i,(key,name) in enumerate(STAGES.items()):
        x=172+i*165
        for j,(field,_,color) in enumerate(fields):
            rate=report["stats"][key][field]["f1"]
            bx=x+(j-1)*46
            if rate is not None:
                height=420*rate
                parts.append(f'<rect x="{bx-16}" y="{560-height:.3f}" width="32" height="{height:.3f}" fill="{color}" rx="3"/>')
                label(bx,round(550-height,3),f"{rate*100:.1f}",15,600,color,"middle")
            else:
                label(bx,552,"—",14,600,color,"middle")
        label(x,593,name,18,600,"#163850","middle")
    parts.append('<line x1="915" y1="112" x2="915" y2="615" stroke="#889ba8" stroke-dasharray="6 5"/>')
    label(40,651,"前五列包含暂缓项。虚线右侧仅保留获准进入候选图的动作，仍以全部参考项为分母。",17)
    label(40,683,"数据来源    第三轮冻结参考预标注与离线回放    ·    数值单位为百分比，保留一位小数。",15,400,"#536b7b")
    parts.append("</g></svg>")
    FIG.write_bytes(("\n".join(parts)+"\n").encode("utf8"))


def main():
    panel=json.loads(v.PANEL.read_bytes())
    labels=json.loads(v.LABELS.read_bytes())
    rows=read("分阶段评分")
    report=read("独立评估统计")
    bundle,graph=read("作用范围证据"),read("候选子图")
    info=diagnostics(rows,report,bundle,graph)
    worksheet(panel,labels,rows,report,bundle,graph,info)
    figure(report)
    ev.run.b.write_json(v.OUT/"补充诊断.json",info)
    print(info["missed"],info["preview"],info["by_document"],info["probes"]["scope"])


if __name__=="__main__":
    main()
