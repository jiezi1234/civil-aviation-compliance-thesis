"""Build an offline, read-only evidence reader and article index for the archived whole-rule trial."""
from pathlib import Path
from tempfile import TemporaryDirectory

import caac_whole_diagnostics as diagnostics
import caac_whole_reread as reread
from caac_whole_diagnostics import graph
from caac_whole_archive import ctx, sg, ensure, mt, review, decode, firewall, REPORT, ROOT, isolated, transfer

TEMPLATE=Path(__file__).with_suffix(".html")
HTML=ctx.DOC/"40-业务规则逐项核验.html"
INDEX=ctx.DOC/"40-核验索引.md"

# After-the-fact reading guide. Excluded from sampling, prediction, correction, and scoring.
GUIDE={
    "Q01":(32,"禁止范围落在使用某种方式，还是传递特定事项？对照完整短语和两个谓词。"),
    "Q02":(112,"区分三个平台共同发布与只在指定平台发布。核对两处同名谓词。"),
    "Q03":(146,"“该服务”回指什么？服务对象、接受者和实际提供者要分开看。"),
    "Q04":(57,"“其”解释设备保障人员的归属。核对取得执照的主体有没有切换。"),
    "Q05":(14,"对比制定方案和负责协调落实的人。第一项仍缺版本确认及独立签署。"),
    "Q06":(93,"检查谁负责协调、谁参与具体利用活动，以及“减少”是否仅表达目的。"),
    "Q07":(68,"区分首次报告和后续报送的期限。前一个接收方能否沿用，仍需证据。"),
    "Q08":(127,"核对每一处分支的违规人、处置机关与禁限期。留意重复条号和字体异常。"),
    "Q09":(83,"比较受约束单位与执行机关。引述第二十二条只解释触发背景。"),
    "Q10":(96,"逾期与危害后果属于不同分支。还要检查基础违法条件是否向下传递。"),
    "Q11":(52,"“已经死亡的除外”限定哪一个告知对象？对照整组复核和分项复核的分歧。"),
    "Q12":(25,"时间窗口、提前量和节假日例外的作用范围不同。保留底稿中的全角数字。"),
    "Q13":(28,"核对“情形之一”和每个变更事项，避免把任选条件改成全部满足。"),
    "Q14":(30,"区分行政检查背景与各个禁止容错的条件。留意同一分项内部的限定。"),
    "Q15":(86,"驾驶员承接到两个分项。重点核对禁止飞行的航路范围。"),
    "Q16":(15,"包机方是合同相对方。对照旧标注里的主体栏及下一句合同最低内容。"),
    "Q17":(51,"区分申请人简称与外部定义。“如需要”只跟随相邻材料。"),
    "Q18":(27,"后一句明确写了管制单位。前一句“执行”和“采用”的执行人仍待确认。"),
    "Q19":(80,"先看投诉范围，再区分投诉人和受托人。第二条的引用不自动引入新的动作。"),
    "Q20":(107,"核对最低实习时长与完成期限。两者都有数字，但起算方式不同。"),
    "Q21":(89,"原文把“每年”写在组织复训的位置。对照三项学时下限及旧标注。"),
    "Q22":(92,"列项大多沿用通用机场运营人。“熟悉”可能切换到参训人员，保留空位。"),
    "Q23":(39,"“第一时间内”没有给出固定分钟数。区分失联条件和后续报告。"),
    "Q24":(11,"系统是被描述的技术对象。查阅简称线索，避免据此填入法定执行人。"),
    "U01":(65,"检查必填项和选填项的差别。后一种情况还受是否涉及该要素限制。"),
    "U02":(72,"核对各岗位的连续值勤、工作和休息时间。载体为学习资料。"),
    "U03":(43,"核对代管情形、制定和实施的责任主体，以及代管终止时间。"),
    "U04":(32,"发放与登记是相邻动作。附件号本身不能证明附件中的具体要求。"),
    "U05":(93,"人数包含旅客和机组。对照下方正反题，检查复核标签与理由是否一致。"),
    "V01":(56,"把“安排”与被安排人员的“接收、处理”分层。后两项需要重新复核。"),
    "V02":(200,"把分类说明和运输单位确定信息的要求分开读。"),
    "V03":(98,"留意技术说明中的目的短语。区分发动机状态与人的动作。"),
    "V04":(35,"“由……负责”提供执行主体。查看缺少典型情态词的句子如何处理。"),
    "V05":(73,"按报告层级和频次逐项核对，区分制度概述与具体报送。"),
    "V06":(155,"分清允许省略和另行增加的内容。检查片段是否从别条引文中间开始。"),
    "V07":(88,"监管要点与前段要求分开。协调者和实际开展评估者可能不同。"),
    "V08":(54,"“旅检大厅内”指地点。核对“必要时可设置”中的许可条件。"),
    "V09":(44,"片段含不配对的右括号，需回看原页。字段匹配不能证明切分完整。"),
    "W01":(211,"并排检查限定主体、核心称谓和举例。多次“颁发”和“担任”按位置区分。"),
    "W02":(344,"本项有“如果需要”，上层还有文件缺陷条件。层级关系保留两种读法。"),
    "W03":(17,"区分类别、示例与判定动作。留意“高于2% （含）”中界限用语的冲突。"),
    "W04":(59,"适用范围、对人员的培训要求与组织管理活动分开核对。"),
    "W05":(25,"条款号只说明要求来自哪里，不能当作执行人。"),
    "W06":(105,"先读适用范围，再核对共同受约束的各方及并列连接词。"),
}


def pick(x,names):
    return {k:x[k] for k in names.split() if k in x}


def checks(audit):
    result={}
    pre=ctx.read(ROOT/"预设复核题.json")
    pairs=ctx.read(ROOT/"正反单项题.json")
    runs=ctx.read(firewall.REPORT)["results"]
    for name in ("contrasts","initial","repeated"):
        round_name="round1" if name=="initial" else "round2"
        stats=audit["tests"][name]["rows"]
        for r,t in zip(runs[name]["rows"],stats,strict=True):
            sid,key=r["sid"],r["key"]
            k=key.split("/")[1]
            src=pairs[sid][int(k)] if name=="contrasts" else pre[sid][k]
            ensure((sid,key,r["expected"])==(t["sid"],t["key"],src["expected"]),"Control order mismatch")
            vote=audit[round_name]["votes"][sid][key]
            result.setdefault(sid,[]).append(dict(stage=name,**r,**pick(src,"question answer anchor"),
                                                valid=t["valid"],overlap=t["anchor_overlap"],
                                                raw=t["raw"],reason=vote["reason"],evidence=vote["evidence"]))
    return result


def groups(clauses,whole):
    result=[]
    for g,rule in zip(clauses["groups"],whole["rules"],strict=True):
        ensure(g["id"]==rule["id"],"Original group id changed")
        row=pick(rule,"id s cond join op m via exc cue ref")
        row["acts"]=[pick(a,"id h b to docs time num alt") for a in rule["acts"]]
        result.append(row)
    return result


def item(x):
    row=pick(x,"id origin event subjects bodies scope conditional exceptions lists embedded amounts "
               "object_options coreference supplemental flags repairs parent classification barriers "
               "claim_sha blind num")
    row["triage"]=pick(x["triage"],"route role content_revision rule action checks")
    row["votes"]={k:[pick(q,"evidence tag usable reason errors") for q in v.values()]
                  for k,v in x["review"].items() if k in ("group_votes","act_votes")}
    return row


def build():
    dataset=graph.load()
    rows=dataset["cases"]
    extra=diagnostics.build()
    ensure(extra==ctx.read(diagnostics.OUT),"Missing or stale diagnostic view")
    meta=ctx.read(REPORT)
    comparison=reread.build()
    ensure(comparison==ctx.read(reread.REPORT),"Stale independent comparison")
    audit=ctx.read(review.AUDIT)
    controls=checks(audit)
    before=ctx.read(mt.REPORT)["development"]["cases"]
    v,w=ctx.read(isolated.TRIAL),ctx.read(transfer.TRIAL)
    raw={sid:z for q in (ctx.read(decode.DECODED),v["predictions"],w["predictions"])
         for sid,z in q["runs"]["whole"].items()}
    ensure(set(rows)==set(GUIDE)==set(raw),"Guide is incomplete")
    cases={}
    for sid,c in sorted(rows.items()):
        start,note=GUIDE[sid]
        focus=[x["event"]["focus"][0] for x in c["cards"]]
        ensure(start in focus and len(focus)==len(set(focus)),"Unstable reader target "+sid)
        row=pick(c,"source context links source_warnings held")
        row.update(extra["cases"][sid])
        row["comparison"]=comparison["cases"][sid]["items"]
        row.update(start=start,guide=note,groups=groups(c,raw[sid]),controls=controls.get(sid,[]),
                   detached=[dict(reason=q["reason"],span=q["original"]["event"]["focus"]) for q in c["detached"]],
                   items=[item(x) for x in c["cards"]])
        if sid.startswith("U"):
            row["checks"]=[i for i in meta["grades"]["additional_checkpoints"]["rows"] if i["sid"]==sid]
        else:
            if sid.startswith("Q"):
                first=before[sid]["previous"]
            elif sid.startswith("V"):
                first=v["grades"]["cases"][sid]["typed"]
            else:
                first=w["grades"]["cases"][sid]["structured"]
            row["first"]=first["complete"]["tp"]
            ensure(first["complete"]["tp"]+first["complete"]["fn"]==row["differences"]["total"],
                   "Reference denominator changed")
        cases[sid]=row
    ensure(sum(len(x["controls"]) for x in cases.values())==160,"Incomplete control results")
    ensure(sum(len(x["items"]) for x in cases.values())==151,"Incomplete items")
    return dict(cases=cases,archive=graph.ARCHIVE_SHA,issued=0,read_only=True)


def render(data):
    template=TEMPLATE.read_text("utf-8")
    ensure(template.count("@@ENTRIES@@")==1,"Bad reader template")
    encoded=sg.pack(data).replace("&",r"\u0026").replace("<",r"\u003c").replace(">",r"\u003e")
    return template.replace("@@ENTRIES@@",encoded)


def index(data):
    a=["# 业务规则核验索引","",
       "选编号进入[离线核验页](./"+HTML.name+")。每条直达建议先读的动作。数字按动作类型、位置和六类角色逐字计算，仅用于核对程序与预标注的差异。没有一项据此获得业务发布资格。","",
       "参见[上下文补全](../38-上下文补全与跨条证据.md)、[抽取回放](../39-完整业务规则抽取与回放.md)和[独立语义复核](../40-独立语义复核与错误归因.md)。"]
    for group,title in [("Q","既有开发样本"),("U","补充文本检查"),("V","短条文隔离测试"),("W","迁移测试")]:
        a.extend(["","## "+title,""])
        col={"Q":"旧候选 → 回放","U":"检查点覆盖","V":"首测 → 回放","W":"首测 → 回放"}[group]
        a.extend([f"| 条文 | 载体 | {col} | 先看什么 |","|---|---|---|---|"])
        for s,c in data["cases"].items():
            if not s.startswith(group):
                continue
            z=c["source"]
            name=z["title"].replace("|","｜").replace("\n"," ")+" "+z["label"]
            if g:=c["differences"]:
                rate=f'{c["first"]}/{g["total"]} → {g["exact"]}/{g["total"]}'
            else:
                rate=f'{sum(q["passes"] for q in c["checks"])}/{len(c["checks"])}'
            a.append(f'| [{s}](./{HTML.name}#{s}-{c["start"]}) | {name} | {rate} | {c["guide"]} |')
    return "\n".join(a)+"\n"


def put(path,text):
    path.parent.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=path.parent) as tmp:
        f=Path(tmp)/path.name
        f.write_bytes(text.encode("utf-8"))
        f.replace(path)


if __name__=="__main__":
    data=build()
    put(HTML,render(data))
    put(INDEX,index(data))
    print(len(data["cases"]),HTML.stat().st_size)
