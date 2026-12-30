"""根据归档会话重建逐题核对表，无需模型、数据库或网络。"""

import json
from pathlib import Path
import re

BASE = Path(__file__).resolve().parents[1] / "附件/17-文件与版本定位"


def read(name):
    return json.loads((BASE / (name + ".json")).read_text("utf8"))


def sessions(name):
    block = (BASE / (name + ".jsonl")).read_text("utf8").splitlines()[1:-1]
    return {item["key"]:item["turns"] for item in map(json.loads,block)}


ROWS = read("articles")
SCORES = read("results")
PLAN = read("cases")
REVIEW = read("report")
UI = read("examples")["runs"]


def brief(s,n=78):
    text=re.sub(r"\s+"," ",s).strip().replace("|","｜")
    return text if len(text)<=n else text[:n-1]+"…"


def result(t):
    refs=t["citations"]
    if not refs:
        return brief(t["answer"])
    parts=[brief(t["answer"],54)] if t["paths"] else []
    for c in refs:
        r=ROWS[c["unit_id"]]
        parts += [f"{r['catalog_code'] or r['title']} {r['label']}<br>"+brief(c["focus"])]
    return "<br>".join(parts)


def target(case):
    ids=case["targets"]
    if not ids:
        return "此轮不应引用任何条文"
    req=case["required"]
    out=[]
    if req:
        out.append("、".join(req))
    for u in ids:
        r=ROWS[u]
        out.append(f"《{r['title']}》{r['label']} · {r['catalog_code'] or r['source_id']}")
        if len(ids)==1 and not req:
            out.append(brief(r["body_text"],62))
    return "<br>".join(out)


def show(example):
    return "<br>".join(f"{i}. {result(turn)}" for i,turn in enumerate(example,1))


def rows_for(cases, suffix):
    old,new="before"+suffix,"release"+suffix
    before,after=sessions(old),sessions(new)
    for c in cases:
        k=c["key"]
        misses=[i for i,t in enumerate(SCORES[old][k],1) if not t["ok"]]
        fixed=all(t["ok"] for t in SCORES[new][k])
        check="通过" if fixed else "**未通过**"
        title=f"**{k}**<br>"+"<br>".join(f"{i}. {brief(m,146)}"for i,m in enumerate(c["messages"],1))
        order=" → ".join(PLAN["rules"][w]for w in c["expect"])
        old_result="原有通过" if not misses else "旧版第 "+"、".join(map(str,misses))+" 轮未通过"
        cell=[title,old_result+"<br>"+show(before[k]),check+"<br>"+show(after[k]),order,target(c)]
        yield (not fixed,bool(misses)),"| "+" | ".join(cell)+" |"


def build():
    text=[
        "# 17 逐题核对",
        "",
        "先看上一轮 161 组里仍未通过的 7 组。再看本轮 59 组与定版后 24 组补测，按旧版失误优先排列。两套题的编号分别使用，尤其注意两处 V01 是不同的问题。",
        "",
        "表中摘录会缩短，省略位置用省略号标出。检查完整性时使用未截断的引用范围和正文。"
        "可对照[判定记录](results.json)、[原文与摘要](articles.json)、[页面核对](originals.json)和[补选版本的会话](examples.json)。",
        "",
        "## 上一轮仍未通过的 7 组",
        "",
        "| 上轮编号与问题 | 未补版本时的实际回复 | 原因 | 追加版本后的原文 |",
        "|---|---|---|---|",
    ]
    historical=sessions("release-conversations")|sessions("release-singles")
    tasks=json.loads((BASE.parent/"16-业务条件缺失识别与主动追问/confirmation.json").read_text("utf8"))["task"]
    lookup={r["id"][1:]:r for r in tasks}
    for k in ("V01","B04","E04","V04","B06","E06","V06"):
        subject=lookup[k[1:]]
        first=subject[{"V":"overview","B":"question","E":"complete"}[k[0]]]
        reply=historical[k][-1]
        if k=="V01":
            why="已引用相关条文，仍将“刚发现”标为未回答。本轮保留部分回答判定。"
            extra="与版本无关，未改动判分"
        else:
            why="原脚本未给出版本，继续追问。即使题目给足业务信息，也不能猜测适用版本。"
            last=UI[k][-1]["entry"]
            extra=last["message"]+"<br>"+result(last)
        text.append(f"| **{k}**<br>{brief(first,142)} | {brief(reply['answer'],180)} | {why} | {extra} |")
    for suffix,cases,title in (("",PLAN["cases"],"同题前后对照"),("-probe",read("transfer")["cases"],"定版后补测")):
        miss=REVIEW["groups"]["before"+suffix]["failures"]
        text.extend(["","## "+title,"",f"旧版未通过 {len(miss)} 组。每一轮都符合预期才计整组通过。"
                     f"查看[旧版完整记录](before{suffix}.jsonl)和[新版完整记录](release{suffix}.jsonl)。"])
        rows=list(rows_for(cases,suffix))
        for state,label in (((False,True),"旧版失误，本次通过"),((False,False),"两版都通过"),((True,False),"本次退步"),((True,True),"仍未通过")):
            lines=[s for how,s in rows if how==state]
            if not lines: continue
            text.extend(["","### "+label,"","| 用户原话 | 旧版回答或原文 | 新版回答或原文 | 各轮预期 | 参考要点与原文来源 |",
                         "|---|---|---|---|---|",*lines])
    return "\n".join(text)+"\n"


if __name__=="__main__":
    (BASE/"逐题核对.md").write_text(build(),encoding="utf8",newline="\n")
