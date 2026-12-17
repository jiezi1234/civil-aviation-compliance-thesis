"""Descriptive diagnostics after the lock. Read saved scores, never rerun a model."""
from collections import Counter,defaultdict
from html import escape
import json

import caac_fourth_eval as ev
import caac_validation_report as old

v,p=ev.v,ev.p
SHEET=p.KG/"28-第四轮逐条对照.md"
FIG=p.KG.parent/"图源"/"28-01-第四轮分阶段表现.svg"
STAGES=dict(initial="初始动作",structure="结构处理 v10",prior="全候选 v11",current="全候选 v12",
            prior_anchored="已定位 v11",anchored="已定位 v12",prior_graph="候选图 v11",graph="候选图 v12")
FOCUS=("prior","current","anchored","graph")


def read(name):
    return json.loads((v.OUT/(name+".json")).read_bytes())


def metrics(m):
    return "/".join(str(m[q]) for q in ("tp","fp","fn"))


def diagnostics(rows,report,bundle,g):
    checks={}
    for stage,items in report["probes"].items():
        counters=defaultdict(Counter)
        for x in items:
            key=x.get("role",x["test"])
            counters[key].update(n=1,passed=int(x["passed"]))
            for d in x["details"]:
                counters[key].update(actions=1,found=int(d["found"]),bound=d["covered"],
                                     members=d["total"],exact=int(d["passed"]))
        checks[stage]={k:dict(c) for k,c in counters.items()}
    missing={k:dict(Counter(s for x in rows[k] for s in old.diagnose(x))) for k in FOCUS}
    disposition=Counter()
    reasons=Counter()
    for f in bundle["facts"]:
        if f["fact"]["kind"] not in ("要求","后果"):
            continue
        if not f.get("action"):
            disposition["unlocated"]+=1
        elif f["action"]["action_id"] in g["action_nodes"]:
            disposition["admitted"]+=1
        elif f["status"]=="hold":
            disposition["held"]+=1
        else:
            disposition["group_or_warning"]+=1
        reasons.update(f["remaining"])
    changes={}
    for x,y in zip(rows["prior"],rows["current"],strict=True):
        a,b=(r["scores"]["relation"]["f1"] for r in (x,y))
        tag="无分母" if None in (a,b) else "升" if b>a else "降" if a>b else "平"
        changes[x["sample_id"]]=dict(direction=tag,**ev.audit.v10.old.prev.changes([x],[y]))
    omit={r["sample_id"]:ev.score.summary([x for x in rows["current"] if x["sample_id"]!=r["sample_id"]])["relation"]
          for r in rows["current"]}
    references=Counter()
    clustered={}
    for m in ("action","relation","complete"):
        for i in range(len(rows["current"])):
            ev.require(len({r[i]["scores"][m]["tp"]+r[i]["scores"][m]["fn"] for r in rows.values()})==1,
                       "Per-source denominator drift")
        clustered[m]=dict(hit_all=sum(r["scores"][m]["fp"]==r["scores"][m]["fn"]==0 for r in rows["current"]),
                          no_hit=sum(r["scores"][m]["tp"]==0 for r in rows["current"]))
    by_role={}
    for role in ev.p.LISTS[:-1]:
        info=Counter()
        for row in rows["current"]:
            for bucket,edge in zip(old.diagnose(row),row["errors"]["relation"]["missed"],strict=True):
                if edge[1]==role:
                    info[bucket]+=1
        by_role[role]=dict(info)
        references[role]=sum(info.values())
    ev.require(sum(references.values())==report["stats"]["current"]["relation"]["fn"],"Lost a missed role")
    return dict(checks=checks,missing=missing,by_role=by_role,disposition=dict(disposition),
                holds=dict(reasons),samples=changes,counts=dict(Counter(d["direction"] for d in changes.values())),
                omit=omit,clustered=clustered)


def show(e):
    return " / ".join(old.NAMES[k]+" · "+"、".join(old.show(x) for x in e[k])
                      for k in p.LISTS[:-1] if e[k]) or "无六类角色"


def worksheet(panel,labels,rows,report,bundle,g,info):
    lines=["# 附件 28　第四轮独立样本逐条对照","",
           "[正文](../28-第四轮独立样本验证与泛化能力评估.md)　·　[冻结参考](./28-第四轮参考预标注.json)　·　"
           "[分阶段评分](../../../../data/caac/independent-v13/分阶段评分.json)　·　"
           "[候选图](../../../../data/caac/independent-v13/候选子图.json)","",
           "参考在推理前按原文预标注，未经过第二人或法律专家复标。区间按条文正文的 Unicode 字符从 0 起算，左闭右开。"
           "三联数字依次为命中、误报、漏项。全候选保留暂缓项。候选图按获准动作的字段核对。","",
           "## 同批模型输出的逐条比较","",
           "| 样本 | 抽样线索 | v11 角色 | v12 角色 | 角色 F1 | 新增命中 | 丢失命中 | 新增误报 | 消除误报 |",
           "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: |"]
    for i,s in enumerate(panel["samples"]):
        sid=s["sample_id"]
        delta=info["samples"][sid]
        values=[metrics(rows[k][i]["scores"]["relation"]) for k in ("prior","current")]
        lines.append("| "+" | ".join([sid,s["group"],*values,delta["direction"],
                     *[str(delta[k]) for k in ("gained","lost","introduced","removed")]])+" |")
    lines.extend(["","## 预设专项检查","",
                  "字段按每个指定动作的完整集合比较。动作检查要求全条动作无增无漏。条件组还需逻辑、顺序和动作归属均正确。","",
                  "| 样本 | 检查 | 全候选 v11 | 全候选 v12 | 已定位 v12 | 候选图 v12 |",
                  "| --- | --- | --- | --- | --- | --- |"])
    for i,x in enumerate(report["probes"]["current"]):
        results=["通过" if report["probes"][k][i]["passed"] else "未通过" for k in FOCUS]
        lines.append(f'| {x["sample"]} | {x["desc"]} | '+" | ".join(results)+" |")
    refs={s["sample_id"]:s for s in labels["samples"]}
    lines.extend(["","## 条件组专项的成员核对","",
                  "| 样本 | 动作 | 逻辑 | 位置正确 | 成员命中 | 整组通过 |","| --- | --- | --- | --- | --- | --- |"])
    for x in report["probes"]["current"]:
        if x["test"]!="group":
            continue
        for idx,d in zip(x["indices"],x["details"],strict=True):
            verb=refs[x["sample"]]["reference"][idx]["focus"]
            lines.append(f'| {x["sample"]} | {old.show(verb)} | {x["logic"]} | {"是" if d["found"] else "否"} | '
                         f'{d["covered"]}/{d["total"]} | {"是" if d["passed"] else "否"} |')
    lines.extend(["","## v12 全候选角色漏项的文本对照","",
                  "每个漏项只归一类。先检查动作，再比较同字段的同名异位、重叠区间及其他动作上是否出现相同字段。","",
                  "| 角色 | "+" | ".join(old.BUCKETS)+" |","| --- |"+" ---: |"*len(old.BUCKETS)])
    for field,missing in info["by_role"].items():
        lines.append("| "+old.NAMES[field]+" | "+" | ".join(str(missing.get(k,0)) for k in old.BUCKETS)+" |")
    ar={x["sample_id"]:x["state"] for x in read("动作记录")}
    rr={x["sample_id"]:x["state"] for x in read("角色记录")}
    for i,s in enumerate(panel["samples"]):
        sid=s["sample_id"]
        seg=s["job"]["targets"][0]
        ref=refs[sid]
        lines.extend(["",f'## {sid}　{s["group"]}　·　{s["section"]}',"",
                      f'[{seg["title"]}]({s["url"]})　·　原始单元 '+"**"+seg["unit_id"]+"**","",
                      *["> "+t for t in seg["text"].splitlines()],"",ref["note"],"",
                      f'动作轮 {ar[sid]}，角色轮 {rr.get(sid,"未进入")}。',"",
                      "| 处理范围 | 动作 | 角色 | 完整事件 |","| --- | --- | --- | --- |"])
        for k,label in STAGES.items():
            m=rows[k][i]["scores"]
            lines.append("| "+label+" | "+" | ".join(metrics(m[x]) for x in ("action","relation","complete"))+" |")
        lines.extend(["","| 来源 | 动作与区间 | 角色的原文与区间 |","| --- | --- | --- |"])
        predictions=[("参考",ref["reference"])]
        if sid in report["changed"]:
            predictions.append(("v11",rows["prior"][i]["predicted"]))
        predictions.append(("v12",rows["current"][i]["predicted"]))
        for label,items in predictions:
            for e in items:
                lines.append(f'| {label} | {old.anchor((e["kind"],e["focus"]))} | {show(e)} |')
        lines.append("")
        errors=rows["current"][i]["errors"]
        for kind,title in (("missed","漏项"),("extra","多项")):
            for act in errors["action"][kind]:
                lines.append(f'- 动作{title}　{old.anchor(act)}')
            for act,role,x in errors["relation"][kind]:
                lines.append(f'- 角色{title}　{old.anchor(act)}　{old.NAMES[role]}　{old.show(x)}')
        for a in bundle["subject_audit"]:
            if a["sample_id"]==sid:
                for change in a["changes"]:
                    term=change["term"]
                    name=ev.current.REASONS[change["rule"]]
                    op="采用" if change["op"]=="apply" else "排除"
                    lines.append(f'- v12 {op}{change["role"]}“{term["text"]}”　{name}')
        decisions=[]
        for f in bundle["facts"]:
            if f["sample_id"]!=sid or f["fact"]["kind"] not in ("要求","后果"):
                continue
            state="入图" if f.get("action",{}).get("action_id") in g["action_nodes"] else "暂缓"
            reason="、".join(f["remaining"])
            decisions.append(f["fact"]["focus"]+"（"+state+("，"+reason if reason else "")+"）")
        lines.extend(["","候选图处理　"+(" / ".join(decisions) or "无动作候选")])
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def figure(report):
    parts=['<svg xmlns="http://www.w3.org/2000/svg" width="1150" height="694" viewBox="0 0 1150 694">',
           '<title>第四轮独立样本的严格微平均 F1</title>',
           '<rect width="1150" height="694" fill="white"/>',
           '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#153551">']
    def label(x,y,text,size=17,weight=400,color="#153551",anchor="start"):
        parts.append(f'<text x="{x}" y="{y}" fill="{color}" text-anchor="{anchor}" font-size="{size}" '
                     f'font-weight="{weight}">{escape(text)}</text>')
    label(38,53,"第四轮独立验证    /    不同处理阶段的严格匹配 F1",27,700)
    refs=report["stats"]["current"]
    n=lambda k:refs[k]["tp"]+refs[k]["fn"]
    label(40,88,f'{report["samples"]} 份新文件    ·    {n("action")} 个参考动作    ·    {n("relation")} 条参考角色关系',17,400,"#506b80")
    cols=[("action","动作","#355b85"),("relation","角色关系","#07816d"),("complete","完整事件","#ae6026")]
    label(40,143,"评估范围",18,600)
    for i,(_,name,c) in enumerate(cols):
        label(242+i*302,143,name+"  F1",18,700,c)
    for i,(k,name) in enumerate(STAGES.items()):
        y=188+i*53+11*(i//2)
        highlight=k in ("current","anchored","graph")
        if highlight:
            parts.append(f'<rect x="28" y="{y-25}" width="1094" height="46" fill="#eff7f6" rx="5"/>')
        if not i%2:
            parts.append(f'<line x1="30" x2="1120" y1="{y-31}" y2="{y-31}" stroke="#c9d9df"/>')
        label(41,y+4,name,17,600 if highlight else 400)
        for j,(field,_,c) in enumerate(cols):
            x=242+j*302
            parts.append(f'<rect x="{x}" y="{y-11}" width="182" height="16" rx="3" fill="#e2eaf0"/>')
            rate=report["stats"][k][field]["f1"]
            if rate is not None:
                parts.append(f'<rect x="{x}" y="{y-11}" width="{182*rate:.3f}" height="16" rx="3" fill="{c}"/>')
            label(x+259,y+4,"—" if rate is None else f"{rate:.2%}",17,600,c,"end")
    label(40,644,"各列横条从 0 到 100%。所有范围均保留完整参考分母，浅绿色标出本轮 v12 的三种统计范围。",16)
    label(40,673,"同一批模型回复离线回放。全候选含暂缓项，候选图按已获准动作的角色字段核对。",15,400,"#526f85")
    parts.append("</g></svg>")
    FIG.write_bytes(("\n".join(parts)+"\n").encode("utf8"))


def main():
    panel=json.loads(v.PANEL.read_bytes())
    labels=json.loads(v.LABELS.read_bytes())
    rows,report=read("分阶段评分"),read("独立评估统计")
    bundle,g=read("主体与条件证据"),read("候选子图")
    ev.require(report["lock"]==p.sha(v.LOCK.read_bytes()),"Report not bound to lock")
    info=diagnostics(rows,report,bundle,g)
    worksheet(panel,labels,rows,report,bundle,g,info)
    figure(report)
    ev.run.batch.write_json(v.OUT/"补充诊断.json",info)
    print(info["missing"]["current"],info["disposition"],info["counts"])


if __name__=="__main__":
    main()
