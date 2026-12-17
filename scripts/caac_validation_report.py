"""Human-readable audit of the immutable validation results. Does not call a model."""
import json
from collections import Counter

import caac_validation as v
import caac_role_eval as rv

SHEET = v.p.KG/"20-独立验证逐条对照.md"
NAMES = dict(actors="执行", recipients="接收或处理对象", times="时间", conditions="条件", exceptions="例外", materials="材料")


def pct(x):
    return "—" if x is None else f"{x:.1%}"


def anchor(pair):
    kind,(start,end,word)=pair
    return f"{kind}·{word} [{start},{end})"


def show(term):
    start,end,word=term
    return word.replace("|","｜").replace("\n"," / ") + (f" [{start},{end})" if start>=0 else "（未唯一定位）")


def events(values):
    return "、".join(anchor((e["kind"],e["focus"])) for e in values) or "无"


BUCKETS = ("动作未对齐", "同文异位", "区间重叠", "其他动作有同一角色", "其余缺口")


def diagnose(row):
    """Post-hoc text comparisons only. These are observations, not inferred causes."""
    def anchor_key(a):
        return a[0],tuple(a[1])
    predicted = {(e["kind"],tuple(e["focus"])) for e in row["predicted"]}
    def classify(a,k,term):
        if anchor_key(a) not in predicted:
            return BUCKETS[0]
        others=[x for b,r,x in row["errors"]["relation"]["extra"]
                if b==a and k==r]
        if any(x[2]==term[2] for x in others):
            return BUCKETS[1]
        if any(max(term[0],x[0])<min(term[1],x[1]) for x in others):
            return BUCKETS[2]
        if any((e["kind"],tuple(e["focus"]))!=anchor_key(a) and term in e[k]
               for e in row["predicted"]):
            return BUCKETS[3]
        return BUCKETS[4]
    result=[classify(*edge) for edge in row["errors"]["relation"]["missed"]]
    if (len(result)!=row["scores"]["relation"]["fn"] or
            len(result)-result.count(BUCKETS[0])!=row["scores"]["roles_on_matched_actions"]["fn"]):
        raise ValueError("Inconsistent error partition")
    return result


def changes(before,after):
    def counts(values):
        return Counter((r["sample_id"],k,a[0],tuple(a[1]),tuple(t))
                       for r in values for a,k,t in r["errors"]["relation"]["missed"])
    x,y=counts(before),counts(after)
    return sum((x-y).values()),sum((y-x).values())


def diagnostics(diffs):
    counts=Counter()
    lines=[]
    for row in diffs["after"]:
        detail=Counter(diagnose(row))
        counts.update(detail)
        lines.append("| "+row["sample_id"]+" | "+" | ".join(str(detail[k]) for k in BUCKETS)+" |")
    lines.append("| 合计 | "+" | ".join(str(counts[k]) for k in BUCKETS)+" |")
    gain,loss=changes(diffs["before"],diffs["after"])
    return ["","## 漏项出现在哪里","",
            f"角色校核新命中 {gain} 条参考关系，同时有 {loss} 条原来命中的关系在校核后未命中。"
            "下表仅拆解校核后的漏项，按列从左到右顺序归类，每条漏项只计一次。","",
            "先核对动作类别、词和区间。动作对齐后，在同一动作同一字段的多项中，先找原文相同但位置不同或未定位的片段，再看区间是否重叠。"
            "接着检查其他动作是否有同字段、同原文和同区间的片段。其余情况归入最后一列。"
            "这些是评分后补充的文本特征，不能单凭重叠判定语义正确，也不能把其余缺口都算成模型遗漏。","",
            "| 编号 | "+" | ".join(BUCKETS)+" |","| --- |"+" ---: |"*len(BUCKETS),*lines]


def stage_diagnostic(panel,labels,diffs):
    """Supplementary replay, holding even actions without verified slots fixed."""
    base=json.loads((v.OUT/"动作证据.json").read_bytes())
    records=json.loads((v.OUT/"角色记录.json").read_bytes())
    jobs=rv.run.by_job(base)
    totals=Counter()
    middle=[]
    for sample,label,record,x,y in zip(panel,labels,records,diffs["before"],diffs["after"],strict=True):
        sid=sample["sample_id"]
        if record["sample_id"]!=sid or record["state"]!="success" or record["issues"]:
            raise ValueError("Missing role response")
        job=sample["job"]
        facts=jobs[job["job_id"]]
        inv=rv.run.rc.inventory(job,facts)
        slots={s["fact_id"]:i for i,s in inv["slots"].items()}
        offered={(c["start"],c["end"],c["text"]) for c in inv["candidates"].values()}
        anchors={(s["kind"],(s["start"],s["end"],s["verb"])) for s in inv["slots"].values()}
        for (kind,a),k,term in y["errors"]["relation"]["missed"]:
            if (kind,tuple(a)) in anchors:
                totals["offered" if tuple(term) in offered else "unlisted"]+=1
        events=[]
        for f in facts:
            if f["fact"]["kind"] not in ("要求","后果"):
                continue
            event=rv.score.as_event(f,base["spans"])
            if f["fact_id"] in slots:
                totals["slots"]+=1
                event.update({k:[] for k in rv.score.ROLES})
                for item in record["links"]:
                    field=rv.scope.FIELDS.get(item["role"])
                    if item["slot"]==slots[f["fact_id"]] and not item["pending"] and field:
                        event[field].append((item["start"],item["end"],item["text"]))
            else:
                totals["unchanged"]+=1
                if "unverified_action_position" not in f["remaining"]:
                    raise ValueError("Unexpected reason for a missing slot")
            events.append(event)
        ref=rv.score.units(label["reference"])
        pred=rv.score.units(events)
        for row in (x,y):
            if Counter(pred["action"])!=Counter(rv.score.units(row["predicted"])["action"]):
                raise ValueError("Action set changed")
        middle.append(dict(sample_id=sid,errors={"relation":dict(
            missed=rv.score.diff(ref["relation"],pred["relation"]),
            extra=rv.score.diff(pred["relation"],ref["relation"]))}))
    summary=[]
    for rows in (diffs["before"],middle,diffs["after"]):
        fn=sum(rv.errors(rows,"missed").values())
        fp=sum(rv.errors(rows,"extra").values())
        n=sum(r["scores"]["relation"]["tp"]+r["scores"]["relation"]["fn"] for r in diffs["before"])
        summary.append(rv.score.metrics(n-fn,fp,fn))
    raw,final=[rv.errors(rows,"missed") for rows in (middle,diffs["after"])]
    totals["lost"]=sum((final-raw).values())
    totals["gained"]=sum((raw-final).values())
    return totals,summary,final-raw


REASONS=dict(cross_sentence="跨句",cross_branch="跨分支",unknown_transfer="传递关系不明",
             unclear_time="时间不明确",not_confirmed="未确认",basis_or_purpose="改为依据或目的")


def check_decisions(roles,diffs,lost):
    """Compare held decisions and lost correct edges to the same final reference gaps."""
    facts={f["fact_id"]:f for f in roles["facts"]}
    missing=rv.errors(diffs["after"],"missed")
    tracked=lost.copy()
    pending=Counter()
    details=[]
    for d in roles["role_decisions"]:
        f=facts[d["fact_id"]]
        a=f["action"]["focus"]
        anchor=(f["fact"]["kind"],(a["start"],a["end"],a["text"]))
        term=d["start"],d["end"],d["text"]
        prefix=d["sample_id"],*anchor
        field=rv.scope.FIELDS.get(d["role"])
        if d["status"]=="pending":
            key=(*prefix,field,term)
            bucket="other" if not field else ("match" if missing[key]>0 else "unmatched")
            if bucket=="match":
                missing[key]-=1
            pending[d["reason"],bucket]+=1
        for key,count in tracked.items():
            if count and prefix==key[:3] and term==key[4] and (d["status"]=="pending" or key[3]!=field):
                tracked[key]-=1
                details.append((d["sample_id"],anchor,key[3],term,d["reason"],d["status"],d["role"]))
                break
    if sum(tracked.values()):
        raise ValueError("Unexplained lost edge in supplementary analysis")
    return pending,sorted(details)


def decision_notes(roles,diffs,lost):
    pending,details=check_decisions(roles,diffs,lost)
    lines=["","## 程序校核阶段丢失的命中","",
           "以下比较角色模型判断与程序校核后的结果。先按原文位置和动作匹配，再查对应的角色判定。"
           "待核表覆盖全部暂缓联系，其中六类以外的联系单列。未匹配到漏项的候选仍需结合原文判断。","",
           "| 暂缓原因 | 对应严格漏项 | 未对应严格漏项 | 六类以外 |","| --- | ---: | ---: | ---: |"]
    for reason in sorted({key[0] for key in pending}):
        lines.append("| "+REASONS.get(reason,reason)+" | "+" | ".join(
            str(pending[reason,k]) for k in ("match","unmatched","other"))+" |")
    lines+=["","| 编号 | 动作及区间 | 参考角色 | 片段 | 校核处理 |",
            "| --- | --- | --- | --- | --- |"]
    for sid,action,field,term,reason,status,role in details:
        outcome="暂缓，"+REASONS.get(reason,reason) if status=="pending" else "改为"+role
        lines.append(f"| {sid} | {anchor(action)} | {NAMES[field]} | {show(term)} | {outcome} |")
    return lines


def stage_notes(panel,labels,diffs,roles):
    counts,summary,lost=stage_diagnostic(panel,labels,diffs)
    return ["","## 补充核查角色判断的中间结果","",
            f"在固定动作上，{counts['slots']} 个动作有可供角色判断的位置，另有 {counts['unchanged']} 个动作未通过位置核验。"
            "下表中间行只替换前者的六类角色，使用角色模型明确肯定的联系，其余动作沿用原字段。三行保持相同动作与参考分母。此项在评分后补充。","",
            "| 阶段 | 命中 | 多项 | 漏项 | 精确率 | 召回率 | F1 |","| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            *[f'| {k} | {m["tp"]} | {m["fp"]} | {m["fn"]} | {pct(m["precision"])} | {pct(m["recall"])} | {pct(m["f1"])} |'
              for k,m in zip(("初始字段","角色模型判断并保留未核验动作","程序校核后"),summary)],"",
            f"从中间行到最终行，程序校核增加 {counts['gained']} 条命中，同时失去 {counts['lost']} 条命中。"
            f"对于最终漏项中动作已对齐且能进入角色判断的部分，{counts['offered']} 条的目标片段原本就在候选表里，"
            f"{counts['unlisted']} 条未直接列出完全一致的区间。候选表只提供提示，模型还可以补充原文中位置唯一的片段。",
            *decision_notes(roles,diffs,lost)]


def report():
    panel=json.loads(v.PANEL.read_bytes())["samples"]
    labels=json.loads(v.LABELS.read_bytes())["samples"]
    stats=json.loads((v.OUT/"独立评估统计.json").read_bytes())
    diffs=json.loads((v.OUT/"评分差异.json").read_bytes())
    roles=json.loads((v.OUT/"角色证据.json").read_bytes())
    lines=["# 附件 20　独立验证逐条对照","",
           "[正文](../20-新文件独立验证与泛化能力评估.md)　[冻结清单](./20-评估冻结清单.json)　"
           "[原文和上下文](./20-独立验证样本清单.json)　[预测前标注](./20-独立验证参考预标注.json)　"
           "[评分明细](../../../../data/caac/validation-v5/评分差异.json)　[角色证据](../../../../data/caac/validation-v5/角色证据.json)","",
           "角色校核前后采用同一批动作。汇总表每一行对应独立文件。箭头两端均为严格匹配 F1。"
           "本表记录全部输出，字符区间从条文正文首字起计为零，左闭右开。未唯一定位的项目不计严格命中。","",
           "| 编号 | 抽样分组 | 动作命中 / 参考 | 动作 F1 | 角色 F1 | 完整事件 F1 |",
           "| --- | --- | ---: | ---: | ---: | ---: |"]
    records=list(zip(panel,labels,diffs["before"],diffs["after"],strict=True))
    for s,r,x,y in records:
        sid=s["sample_id"]
        if not sid==r["sample_id"]==x["sample_id"]==y["sample_id"]:
            raise ValueError("Misaligned samples")
        a=y["scores"]["action"]
        def gap(k):
            return " → ".join(pct(z["scores"][k]["f1"]) for z in (x,y))
        lines.append(f'| {sid} | {s["group"]} | {a["tp"]} / {len(r["reference"])} | {pct(a["f1"])} | {gap("relation")} | {gap("complete")} |')
    lines += ["","## 预测前指定的检查","",
              "例外和时间按整条内全部相关关系严格核对，多抽、漏抽和错位均不通过。其他检查按冻结程序中的对应规则执行。",""]
    for probe in stats["probes"]:
        lines.append(f'- {probe["sample"]}　{"通过" if probe["passed"] else "未通过"}　{probe["desc"]}')
    lines += stage_notes(panel,labels,diffs,roles)
    lines += diagnostics(diffs)
    lines += ["","## 原文、预测与差异","",
              "参考说明在模型运行前形成。下列差异只展示程序校核后的结果。动作错配会连带影响该动作的所有角色，不能把多项和漏项相加当成独立错误数。",""]
    for s,r,x,y in records:
        sid=s["sample_id"]
        t=s["job"]["targets"][0]
        lines += [f'### {sid}　{t["title"]}　{t["label"]}',"",
                  f'{s["section"]}　·　{s["group"]}　·　[来源文件]({s["url"]})　·　`{t["unit_id"]}`',"",
                  "> "+t["text"].replace("\n","\n> "),"", "预标注说明　"+r["note"],"",
                  "参考动作　"+events(r["reference"]),"","模型动作　"+events(y["predicted"]),"",
                  "| 差异或漏项分组 | 动作及区间 | 字段 | 片段 |","| --- | --- | --- | --- |"]
        differences=[]
        missing=iter(diagnose(y))
        for key,title in (("missed","漏项"),("extra","多项")):
            for action in y["errors"]["action"][key]:
                differences.append(f"| {title} | {anchor(action)} | 动作 | — |")
            for action,role,term in y["errors"]["relation"][key]:
                category=next(missing) if key=="missed" else title
                differences.append(f"| {category} | {anchor(action)} | {NAMES[role]} | {show(term)} |")
        lines.extend(differences or ["| 一致 | — | 全部被评字段 | — |"])
        lines.append("")
        pending=[d for d in roles["role_decisions"] if d["sample_id"]==sid and d["status"]=="pending"]
        if pending:
            lines.extend(["待核联系　"+"、".join(f'{d["role"]}「{d["text"]}」' for d in pending),""])
    SHEET.write_bytes(("\n".join(lines).strip()+"\n").encode())
    print(SHEET.name,len(records),Counter(s["group"] for s in panel))


if __name__=="__main__":
    report()
