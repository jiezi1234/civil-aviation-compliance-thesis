"""Build the portable evidence reader and a compact external-source register."""
from collections import Counter
from pathlib import Path
import json
import re
from urllib.parse import urlsplit

import caac_general_diagnose as diag
import caac_general_score as score
import caac_general_run as run
from caac_general_lock import ROOT, ctx, sg, ensure
from caac_general_notes import NOTES

HTML=ctx.DOC/"42-独立文件逐条核验.html"
TABLE=ctx.DOC/"41-新文件来源与筛查记录.md"
SUMMARY=ctx.DOC/"42-首次验证汇总.json"
TEMPLATE=Path(__file__).with_suffix(".html")


def clean_link(url):
    parts=urlsplit(url)
    ensure(parts.scheme=="https" and parts.hostname.endswith(".gov.cn") and not parts.username
           and not parts.password and not any(ch in url for ch in ' <>"\r\n'),"Unexpected official URL")
    return url


def card_data(card):
    origin=card["review"]
    return dict(body=card["bodies"],triage=card["triage"],revision=card.get("changed_fields",{}),
                constraints=card["barriers"], flags=card["flags"],claim=card["claim_sha"],
                group=list(origin["group_votes"].values()),atom=list(origin["act_votes"].values()),
                alternatives=card["object_options"],cue=card["event"].get("cue"))


def dataset():
    result=ctx.read(score.REPORT)
    data=ctx.read(score.pred.PREDICTED)
    actions=score.events(data)
    raw=ctx.read(run.RECORDS[0])["replies"]
    controls=ctx.read(score.reference.CONTROLS)
    refs={q["sample_id"]:q for q in ctx.read(score.reference.REFERENCE)["samples"]}
    sources=ctx.read(run.sample.PACKETS)
    papers=ctx.read(run.sample.PANEL)["entries"]
    evidence=ctx.read(diag.REPORT)
    precedents=ctx.read(run.src.INDEX)["items"]
    items={}
    for meta in papers:
        sid=meta["id"]
        c=sources[sid]
        rec=evidence["cases"][sid]
        carrier=precedents[meta["source"]]
        clean_link(meta["url"])
        clean_link(meta["page"])
        cards=[card_data(card) for card in data["cases"][sid]["cards"]]
        checked=sorted([x for x in result["reviewer"]["items"] if x["sid"]==sid],key=lambda x:not x["truth"])
        statistics=result["grades"]["cases"][sid]["final"]
        actual=actions["final"][sid]
        ensure(len(actual)==len(cards) and len(checked)==2,"Missing candidate detail")
        ensure({x["index"] for x in rec["rows"]+rec["extra"] if x["index"] is not None}==set(range(len(cards))),
               "Incomplete candidate pairing")
        items[sid]=dict(meta=meta,source=c["T"]["span"][2],contexts=c["context"],links=c["links"],
              carrier=carrier["file"],note=refs[sid]["note"],after=NOTES[sid],
              role_names={k:score.ge.old.NAMES[k] for k in score.ge.ROLES},
              refs=refs[sid]["reference"],actual=actual,cards=cards,details=rec["rows"],extras=rec["extra"],
              grades={k:statistics[k] for k in score.ge.METRICS},probes=checked,
              question=controls[sid]["question"],anchor=controls[sid]["evidence"],
              raw={k:json.loads(raw[k][sid]["text"]) for k in ("whole","blind")})
    ensure(set(items)==set(NOTES)==set(sources),"Missing explanatory note")
    return items


def render(items):
    markup=TEMPLATE.read_text(encoding="utf-8")
    ensure(markup.count("@@ARCHIVE@@")==1,"Wrong template")
    payload=sg.pack(items).replace("<",r"\u003c").replace(">",r"\u003e").replace("&",r"\u0026")
    page=markup.replace("@@ARCHIVE@@",payload)
    ensure(not re.search(r"sk-[A-Za-z0-9_-]{16,}",page),"Private token in reader")
    return page.encode("utf-8")


def table(items):
    text=[
        "# 41　新文件来源与筛查记录","",
        "按首测样本编号列出 30 个文件族。标题连接政府发布页，原件连接原始载体。PDF 的页码按文件内物理顺序计算，可能与印刷页码不同。仅核对文本，未据此认定现行效力。","",
        "每个条号连接相应核验页。[抽样方法](../41-抽取基线冻结与独立文件抽样.md)与[首次验证](../42-新文件首次验证与泛化评估.md)分别说明筛选过程和结果。","",
        "| 编号 | 来源 | 文件及政府发布页 | 目标条款 | 原件 | 字数 | 线索 |",
        "|---|---|---|---|---|---:|---|"]
    agencies=dict(hb="华北局",hd="华东局",db="东北局",xj="新疆局",xb="西北局")
    for sid,x in items.items():
        m=x["meta"]
        t=m["trace"]
        where=agencies.get(m["source"][:2],"其他部门")
        a,b=t["page_start"],t["page_end"]
        location="网页" if not a else f"第 {a} 页" if a==b else f"第 {a}–{b} 页"
        text.append(f'| {sid} | {where} | [{m["title"]}]({m["page"]}) | [{m["label"]}](./{HTML.name}#{sid}) | '
                    f'[{location}]({m["url"]}) | {m["size"]} | {m["stratum"]} |')
    screen=ctx.read(run.sample.BLOCK)
    text+=["","## 文件筛查","",
           "同名另载也计入候选条目。表内各行按文件互斥计数。可解析且通过旧库文件检查的记录需要继续归并近名文件族。","",
           "| 处理结果 | 条目数 |","|---|---:|"]
    text += [f"| {k} | {n} |" for k,n in sorted(Counter(screen["carriers"].values()).items())]
    text+=["","## 核对说明","",
           "共 19 条取自 PDF，另 11 条取自政府网页。对前者逐页渲染检查 24 处目标页面，对后者用独立的 HTML 解析器验证整条连续出现，且紧接下一条条号。G01 的疑似错字“是拽”保留。G09 的许可线索来自申请用语，动作自身为义务。两例维持原分层。","",
           "抽样遇到的两项额外排除如下。执行的是正文和模型可见上下文联合检查。",""]
    text.extend(f"- {uid}，{why}。" for uid,why in screen["rejected"].items())
    text+=["","[来源登记](../../../../data/caac/generalization-v1/02-来源登记.json)　·　[隔离记录](../../../../data/caac/generalization-v1/03-隔离与筛查.json)　·　[入选条号和原件摘要](../../../../data/caac/generalization-v1/03-独立文件清单.json)",""]
    return "\n".join(text).encode("utf-8")


def concise():
    data=ctx.read(score.REPORT)
    return dict(trial=sg.file_sha(score.REPORT),lock=run.src.STUDY,status=data["authority"],issued=data["issued"],
                totals=data["grades"]["totals"],prelabels=dict(actions=data["references"],relations=data["roles"]),
                by_origin=data["by_origin"],strata=data["grades"]["strata"],
                uncertainty=data["grades"]["uncertainty"],scope=data["grades"]["diagnostics"],
                controls=data["reviewer"]["results"],triage=data["triage"],
                cost=ctx.read(score.COST),diagnosis=ctx.read(diag.REPORT)["summary"],
                files={s:{k:x for k,x in vals["final"].items() if k in score.ge.METRICS}
                       for s,vals in data["grades"]["cases"].items()})


if __name__=="__main__":
    rows=dataset()
    HTML.write_bytes(render(rows))
    TABLE.write_bytes(table(rows))
    ctx.freeze(SUMMARY,concise())
    print(len(rows),len(HTML.read_bytes()),sg.file_sha(HTML))
