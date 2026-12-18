"""Score literal signals separately from attachment and end-to-end QA. Never feed scores back."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import json

from caac_rule_challenge import REFERENCE,PANEL,DOC
from caac_rule_scan import FIRST,CURRENT,ROOT,SAMPLE_SHA,scan
import caac_source_graph as sg
from caac_source_graph import ensure

REF_SHA="d0cf51f391f2c25e3d4a70ea0163426ecc78b627bf488a596411455b2c8350a8"
FIRST_SHA="b8c2b5f08d32274419917331d9a858ed96638d10f6be4119f2756c4bf55990ec"
RESULT=ROOT/"跨文件核对.json"
SHEET=DOC/"37-跨文件逐项复算.md"


def simple(item):
    p,a=item["period"],item["anchor"]
    return dict(text=item["span"][2],kind=item["kind"],anchor=a and a[2],period=p and [p["value"],p["unit"]],
                limits=[[b["op"],b["value"],b["unit"]] for b in item["limits"]])


def count(ref,obs):
    gold=Counter(sg.pack(x) for x in ref["quantities"])
    found=Counter(sg.pack(simple(x)) for x in obs["quantities"])
    cue=ref["signal"]
    signals=[[x["kind"],x["span"][2]]+([x["op"],len(x["members"])] if x["kind"]=="list" else [])
             for x in obs["signals"]]
    return dict(hit=sum((gold&found).values()),miss=sum((gold-found).values()),extra=sum((found-gold).values()),
                cue=int(cue is not None and cue in signals),examined_cues=int(cue is not None),
                cues_observed=len(signals),flagged=len(obs["held"]))


def report():
    ensure(sg.file_sha(REFERENCE)==REF_SHA and sg.file_sha(FIRST)==FIRST_SHA and sg.file_sha(PANEL)==SAMPLE_SHA,
           "Changed baseline or reference")
    first=json.loads(FIRST.read_bytes())
    now=json.loads(CURRENT.read_bytes())
    gold=json.loads(REFERENCE.read_bytes())
    ensure(now==scan() and first["sample"]==now["sample"]==gold["sample"],"Changed observations")
    old,new=first["outputs"],now["outputs"]
    refs=gold["entries"]
    panel=json.loads(PANEL.read_bytes())["entries"]
    ensure(set(refs)==set(old)==set(new)=={s["id"] for s in panel},"Rows omitted")
    rows=[]
    with closing(sg.readonly()) as db:
        for s in panel:
            k=s["id"]
            row=sg.get_clause(db,s["unit_id"])
            text=row["body_text"]
            ref=refs[k]
            for q in ref["quantities"]:
                ensure(text.count(q["text"])==1, "Ambiguous reference")
            if ref["signal"]:
                ensure(text.count(ref["signal"][1])==1, "Ambiguous cue")
            rows.append(dict(id=k,doc=row["title"],label=row["label"],unit_id=row["unit_id"],
                             first=count(ref,old[k]),current=count(ref,new[k])))
    sums={t:{p:sum(r[t][p] for r in rows) for p in rows[0][t]} for t in ("first","current")}
    return dict(scope="reused_development_data",panel=SAMPLE_SHA,reference=REF_SHA,first_sha=FIRST_SHA,
                current_sha=sg.file_sha(CURRENT),documents=len(rows),summary=sums,rows=rows,approved=0)


def sheet(data):
    refs=json.loads(REFERENCE.read_bytes())["entries"]
    lines=["# 37　跨文件语义开发样本逐项复算","",
           "[回到完整性验证](../37-业务规则完整性与发布验证.md)　·　[样本清单](./37-跨文件语义开发样本.json)　·　"
           "[复核基准](./37-跨文件语义核对基准.json)　·　[首次识别](../../../../data/caac/rule-semantics-v1/跨文件首次识别.json)　·　"
           "[当前识别](../../../../data/caac/rule-semantics-v1/跨文件当前识别.json)","",
           "本表由助手对照原文作开发预标注。先按文件族和关键词选样，保存首次程序输出，写入核对基准后再对照差异修改规则。"
           "当前结果是同一组样本的回归结果。样本不含第 34 篇的正式预留来源，未标注全部业务关系。","",
           "数值按连续原文、类别、比较方向、数值、单位、起算片段和周期整体匹配。错值同时产生一条未匹配输出和一条遗漏。"
           "线索只核对事先指定的词或分项组。没有逐一标注所有连接词，不能据此计算连接词精确率，也没有测量它们挂接到哪个动作。","",
           "| 样本 | 文件与条号 | 数值命中（首次 → 本轮 / 参考） | 指定线索 | 还需核验 |",
           "| --- | --- | --- | --- | --- |"]
    for x in data["rows"]:
        k=x["id"]
        ref=refs[k]
        n=len(ref["quantities"])
        counts=f"{x['first']['hit']} → {x['current']['hit']} / {n}" if n else "无数值参考"
        signal=(ref["signal"][1]+(" · 命中" if x["current"]["cue"] else " · 缺失")) if ref["signal"] else "未指定"
        title=x["doc"].replace("|","｜").replace("\n"," ")
        lines.append(f"| {k} | {title} {x['label']} | {counts} | {signal} | {ref['note']} |")
    lines+=["","同一数据集上反复开发会高估效果。新的独立样本、法律效力确认与业务审批均须另行完成。"]
    return "\n".join(lines)+"\n"


if __name__=="__main__":
    data=report()
    sg.save(RESULT,data)
    SHEET.write_bytes(sheet(data).encode("utf8"))
    print(sg.pack(data["summary"]))
