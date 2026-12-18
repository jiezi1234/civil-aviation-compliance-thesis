"""Generate the offline scenario reader and a per-action trace from evaluated evidence only."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from itertools import product
from pathlib import Path

import caac_rule_eval as audit
import caac_rule_graph as graph
from caac_rule_graph import logic,sg,read,ensure,fingerprint

DOC=sg.ROOT/"docs/思路总结/知识图谱/附件"
HTML=DOC/"37-规则证据与边界核验.html"
SHEET=DOC/"37-逐条语义核验记录.md"
TEMPLATE=Path(__file__).with_suffix(".html")
REASONS={
"actor_unknown":"未定位执行人或执法方","anchor_missing":"缺少明确的起算点","calendar_basis_required":"未核定计时口径",
"modality_unknown":"未确认义务、禁止或许可","prohibition_period_review":"禁止期间另核","unlocated_field":"部分角色未能定位",
"upstream_hold":"上游有待核项","exception_scope_unclear":"例外修饰对象不明","incomplete_predicate":"动作缺少实质内容",
"qualification_review":"保留限定语并核对适用范围","qualified_default":"通常或原则上仍需保留",
"unmapped_connector":"本句还有未归属的连接词","external_context_review":"有外部依据待查","nested_condition_review":"分项内部还有条件组合",
"sanction_scope_review":"需核对处罚分支","shared_subject_review":"共用主体或规范词待核","condition_scope_unclear":"多个条件的关系不明",
"condition_contains_action":"条件覆盖了主动作","uncalibrated_time":"未给出可换算的时限","action_scope_unclear":"动作组合范围不清",
"multiple_actors_review":"多个主体需消歧","frequency_without_count":"频率未明确次数","multiple_time_roles_review":"多处时间用途不同",
"shared_measure_scope":"合并时长不能分摊到各项","subordinate_event":"频率属于内层动作","time_scope_mismatch":"时间片段可能跨作用范围",
"endpoint_basis_review":"区间是否含端点须复核","dependent_predicate_review":"备选对象后另有职责",
"complement_scope_review":"补充角色需复核","modal_scope_mismatch":"规范词位置不匹配","quantity_scope_unresolved":"附近有未归属的数值",
"choice_scope_unclear":"选择范围不明","list_incomplete":"清单完整性待核","local_material_scope":"部分材料有单独的适用条件",
"fractional_window_review":"保留半年等原文窗口","nested_quantity_review":"次数属于触发情形","recovered_group_unconfirmed":"补回的分项组未复核",
"period_basis_required":"需确认统计周期","minimum_list_review":"最低内容清单不代表全部要求",
"coordinated_phrase_unclear":"并列短语未安全拆分","material_condition_overlap":"材料和条件重叠","measurement_subject_review":"度量对象与义务主体分开核对",
"recipient_exception_review":"例外只与特定对象关联","technical_subject_review":"技术主语不能当责任单位","role_alternative_review":"主体或接收方有备选",
"reference_unresolved":"代词前项需确认","missing_quantity":"数值短语尚未完整绑定","complement_unresolved":"未定位必要的补充角色",
"extended_scope_review":"扩展数值用途待核","conflicting_quantity":"上游数值与原文矛盾","comparator_unresolved":"比较词缺失或发生冲突",
}
AXIS={"conditions":"触发条件","actions":"备选动作","actors":"主体选择","objects":"备选对象","contents":"最低内容清单",
      "materials":"材料选择","recipients":"接收方选择"}
NUMERIC={"comparison":"数量边界","within":"履行期间","interval":"金额区间","frequency":"周期与次数",
         "before_window":"提前窗口","before_offset":"提前量","after_offset":"事后间隔"}
SIGNS={"lt":"<","lte":"≤","gt":">","gte":"≥","eq":"=","stated_offset":"原文给出","stated_count":"原文给出"}
TRI=(True,False,None)


def label(q):
    p=q["period"]
    period=("每"+p["value"]+p["unit"]+" ") if p else ""
    return period+(" 且 ".join(SIGNS[x["op"]]+x["value"]+x["unit"] for x in q["limits"]) or "次数未明示")


def group_title(g):
    return AXIS[g["axis"]]+" · "+("任一" if g["expr"]["op"]=="any" else "全部")


def relation_case(g):
    t=g["expr"]
    terms=list(logic.leaves(t))
    result=[]
    for states in product(TRI,repeat=len(terms)):
        facts={x["key"]:a for x,a in zip(terms,states,strict=True)}
        result.append(str(TRI.index(logic.truth(t,facts))))
    return dict(kind="logic",key=g["id"],case=group_title(g),axis=g["axis"],op=t["op"],
                options=[x["span"][2] for x in terms],out="".join(result),highlights=t["cues"]+[x["span"] for x in terms])


def local_case(x):
    grid=audit.exception_trials(x)
    return dict(kind="local",key=x["id"],case="告知对象的局部例外",axis="exception",
                options=["适用条件组成立",x["exception"]["span"][2].removesuffix("的")],
                people=[x["target"]["span"][2],x["peer"]["span"][2]],
                out=[[TRI.index(k[name]) for name in ("target","peer")] for k in grid],
                highlights=[x["target"]["span"],x["scope"],x["peer"]["span"]])


def quantity_case(q,report):
    bounds=report["numeric"][q["id"]]
    cases=bounds["trials"]
    unit=q["limits"][0]["unit"] if q["limits"] else None
    alternate={"小时":"学时","学时":"小时","日":"工作日","元":"万元","次":"小时","分钟":"小时"}.get(unit)
    role="禁止期间" if "prohibition_period_review" in q["issues"] else "内层频率" if q["binding"]=="embedded_frequency" \
         else "条件内的次数" if q["binding"]=="condition_member" else NUMERIC[q["kind"]]
    title=role+" · "+q["span"][2]
    target=q["target"]
    if "host_phrase" in target:
        title=target["host_phrase"][2]+" · "+label(q)
    return dict(kind="numeric",key=q["id"],case=title,axis=q["kind"],raw=q["span"][2],
                label=label(q),unit=unit,alternate=alternate,anchor=q["anchor"],period=q["period"],
                target=target.get("host_phrase",target["span"])[2],trials=cases,
                highlights=[target.get("host_phrase",target["span"]),q["span"]])


def build(data,report):
    ensure(report["graph_sha256"]==fingerprint(data),"Different graph")
    ensure(sg.file_sha(audit.RISK)==audit.NOTES_SHA,"Different original")
    notes=read(audit.RISK)["rows"]
    docs={}
    with closing(sg.readonly()) as db:
        for x in notes:
            src=x["source"]
            row=sg.get_clause(db,src["unit_id"])
            ensure(all(row[k]==src[k] for k in ("body_sha256","doc_version_id","file_sha256")),
                   "Different source text")
            docs[x["sid"]]=sg.cite(row)
    arr=[]
    page_keys=defaultdict(list)
    def add(case,owners):
        r=data["rules"][owners[0]]
        f=r["event"]["focus"]
        sid=r["sid"]
        case["name"]=sid+"-"+str(f[0])+"-"+case["axis"]
        ensure(all(x["name"]!=case["name"] for x in arr),"ambiguous_link")
        for k in owners:
            page_keys[k].append(case["name"])
        case.update(sid=sid,pos=f[0],verb=f[2],
                    holds=sorted({REASONS[s] for k in owners for s in data["rules"][k]["blocks"]}))
        text=docs[sid]["span"][2]
        for piece in case["highlights"]:
            sg.span(text,*piece)
        arr.append(case)
    for g in data["groups"].values():
        add(relation_case(g),g["owners"])
    for x in data["exceptions"].values():
        add(local_case(x),[x["owner"]])
    for q in data["quantities"].values():
        add(quantity_case(q,report),[q["owner"]])
    order=["Q06-102-actions","Q05-29-objects","Q11-52-exception","Q20-33-comparison","Q21-14-comparison",
           "Q22-108-frequency","Q13-28-conditions","Q16-55-contents"]
    arr.sort(key=lambda x:(order.index(x["name"]) if x["name"] in order else len(order),x["sid"],x["pos"],x["axis"]))
    sources={k:dict(title=x["title"],label=x["label"],text=x["span"][2],sha=x["body_sha256"],page=x.get("page_start"))
             for k,x in docs.items() if any(z["sid"]==k for z in arr)}
    return dict(cases=arr,sources=sources,approved=0),page_keys


def render(payload):
    template=TEMPLATE.read_text("utf8")
    ensure(template.count("@@RULES@@")==1,"Missing data slot")
    safe=sg.pack(payload).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    return template.replace("@@RULES@@",safe)


def worksheet(data,report,jumps):
    notes=read(audit.RISK)["rows"]
    rows=defaultdict(list)
    for r in data["rules"].values():
        rows[r["sid"]].append(r)
    lines=["# 37　逐条语义核验记录","",
           "[回到完整性验证](../37-业务规则完整性与发布验证.md)　·　[交互核验](./37-规则证据与边界核验.html)　·　"
           "[候选图](../../../../data/caac/rule-semantics-v1/规则候选图.json)　·　"
           "[待核工作单](../../../../data/caac/rule-semantics-v1/规则核对单.json)","",
           "下列记录按原始动作的位置排序。动作链接打开第 34 篇核验台。组和数值链接打开对应的边界实验。"
           "旧匹配指位置、规范类别与六项角色一致。待核事项包含证据缺口、额外限定和保守提醒，各原因可以重叠。"
           "全部 80 个动作都未取得审批，不能把“待复核”当作已证实有错。",""]
    for note in sorted(notes,key=lambda n:n["sid"]):
        sid=note["sid"]
        source=note["source"]
        lines.extend([f"## {sid}　{source['title']}　{source['label']}","",
                      f"原文定位 `{source['unit_id']}`","",
                      "| 动作 / 起点 | 旧匹配 | 结构化内容 | 尚需核对 |","| --- | --- | --- | --- |"])
        for r in sorted(rows[sid],key=lambda v:v["event"]["focus"]):
            k=r["id"]
            i,j,w=r["event"]["focus"]
            link=f"[{w} / {i}](./34-业务候选证据核验台.html#{sid}-{i})"
            matched="完整" if report["previous"][k]["full"] else "有差异"
            parts=[group_title(data["groups"][a]) for a in r["groups"]]
            parts+=["仅排除特定对象" for _ in r["exceptions"]]
            parts+=[label(data["quantities"][u]) for u in r["quantities"]]
            ensure(len(parts)==len(jumps[k]),"lost_case_link")
            detail=[f"[{name}](./37-规则证据与边界核验.html#{jump})" for name,jump in zip(parts,jumps[k])]
            detail+=[("相对方" if x["role"]=="counterparty" else "责任范围")+"为"+x["span"][2] for x in r["complements"]]
            text="、".join(detail) or "沿用上游候选"
            risks="、".join(REASONS[b] for b in r["blocks"]) or "可优先复核，仍缺独立确认和版本依据"
            lines.append(f"| {link} | {matched} | {text} | {risks} |")
        extra=data["audit"][source["unit_id"]]["held"]
        if extra:
            lines+=["","未自动归属的数值有"+"、".join("“"+x["span"][2]+"”" for x in extra)+"。"]
        lines+=[""]
    return "\n".join(lines)+"\n"


def generate():
    data,report=read(graph.GRAPH),read(audit.RESULT)
    payload,keys=build(data,report)
    SHEET.write_bytes(worksheet(data,report,keys).encode("utf8"))
    HTML.write_bytes(render(payload).encode("utf8"))
    print("scenarios",len(payload["cases"]),"sources",len(payload["sources"]),"bytes",HTML.stat().st_size)


if __name__=="__main__":
    generate()
