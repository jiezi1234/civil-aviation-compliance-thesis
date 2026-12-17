"""Post-evaluation tables for the direct trial. No model calls."""
from collections import Counter
import json

import caac_direct_score as sc
import caac_fourth_report as display

d = sc.direct
SHEET = d.p.KG / "29-直接抽取逐条对照.md"


def pct(n):
    return "无分母" if n is None else f"{100*n:.2f}%"


def relaxed(rows, refs):
    """Also ignore the event category, for both systems, keeping multiplicity per target."""
    def phrases(events):
        return [(e["focus"][2], k, t[2]) for e in events for k in sc.FIELDS for t in e[k]]
    totals = Counter()
    for r, ref in zip(rows, refs, strict=True):
        d.require(r["sample_id"] == ref["sample_id"], "Different target")
        val = sc.score.compare(phrases(ref["reference"]), phrases(r["predicted"]))
        totals.update({k:val[k] for k in ("tp","fp","fn")})
    return sc.score.metrics(**totals)


def render():
    data = d.load(sc.RESULT)
    d.require(data["lock"]==d.p.sha(d.LOCK.read_bytes()) and data["ledger"]==d.p.sha(d.DB.read_bytes()),
              "Wrong direct experiment")
    panel = d.load(d.v.PANEL)["samples"]
    labels = d.load(d.v.LABELS)["samples"]
    baseline = d.load(d.v.OUT/"分阶段评分.json")["current"]
    rows = data["rows"]
    with d.closing(d.base.rr.read_db(d.DB)) as db:
        replies = {r["sample"]:r["reply"] for r in db.execute("SELECT sample,reply FROM calls")}
    lines = ["# 附件 29　纯模型与混合抽取逐条对照","",
             "[正文](../29-纯大语言模型与混合知识抽取对照.md)　·　"
             "[第四轮参考与混合输出](./28-第四轮逐条对照.md)　·　"
             "[完整计分](../../../../data/caac/llm-only-v1/直接抽取对照.json)","",
             "同一条文内按原文位置严格核对。数字依次是命中、误报、漏项。角色按每个动作分别计数。"
             "纯模型列保留原始回复，表内区间从零开始，左闭右开。","","## 24 份文件逐项比较","",
             "| 样本 | 混合动作 | 直接动作 | 混合关系 | 直接关系 | 混合关系 F1 | 直接关系 F1 | 混合完整命中 | 直接完整命中 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for a,b in zip(baseline,rows,strict=True):
        scores = [a["scores"],b["scores"]]
        cells = [display.metrics(y[k]) for k in ("action","relation") for y in scores]
        cells.extend(pct(y["relation"]["f1"]) for y in scores)
        cells.extend(str(y["complete"]["tp"]) for y in scores)
        lines.append("| "+" | ".join([a["sample_id"],*cells])+" |")
    lines.extend(["","## 评分敏感性","",
                  "第一行是主比较。最后一行是事后诊断。所有行都保留动作和角色原文，"
                  "重复出现的同一组词按次数算，不能跨文件匹配。","",
                  "| 要求 | 混合关系 | 直接关系 | 混合 F1 | 直接 F1 |",
                  "| --- | ---: | ---: | ---: | ---: |"])
    for k,name in (("relation","严格匹配"),("relaxed","忽略原文位置"),(None,"忽略位置及要求或后果类别")):
        metrics = [data[tag][k] if k else relaxed(arr,labels)
                   for tag,arr in (("hybrid",baseline),("direct",rows))]
        lines.append("| "+" | ".join([name,*map(display.metrics,metrics),*[pct(m["f1"]) for m in metrics]])+" |")
    lines.extend(["","## 专项检查","", "| 样本 | 项目 | 混合 | 直接 |","| --- | --- | --- | --- |"])
    for x,y in zip(data["hybrid_probes"],data["probes"],strict=True):
        d.require((x["sample"],x["desc"]) == (y["sample"],y["desc"]), "Unpaired probe")
        fields = [x["sample"],x["desc"],*["通过" if t["passed"] else "未通过" for t in (x,y)]]
        lines.append("| "+" | ".join(fields)+" |")
    lines.extend(["","## 原文、未加工回复与核分依据","",
                  "occurrence 表示同名位置未指定或序号越界，not_literal 表示原文无该连续短语。"
                  "bad_kind 表示类别不在要求和后果之中，bad_array 表示字段未用数组包装。"
                  "程序仅给单个字段值补上列表外层，保留未定位的词和未识别的类别供核查。","",
                  "下方原始 JSON 仅为方便阅读调整缩进。对照表中的 invalid 对应原始 JSON 中超出约定的类别。"])
    for s,ref,old,r in zip(panel,labels,baseline,rows,strict=True):
        sid = s["sample_id"]
        seg, = s["job"]["targets"]
        d.require(sid == ref["sample_id"] == old["sample_id"] == r["sample_id"], "Wrong ID")
        lines.extend(["","### "+sid+"　"+seg["title"],"",*["> "+t for t in seg["text"].splitlines()],
                      "", "预标注依据　"+ref["note"],"",
                      "直接抽取的格式与定位记录　"+("、".join(k+" × "+str(n)
                              for k,n in Counter(r["issues"]).items()) or "无"),"",
                      "| 来源 | 动作 | 原文角色及区间 |","| --- | --- | --- |"])
        for who,items in (("参考",ref["reference"]),("混合",old["predicted"]),("直接",r["predicted"])):
            for e in items:
                lines.append("| "+who+" | "+e["kind"]+"·"+display.old.show(e["focus"])+" | "+display.show(e)+" |")
        lines.extend(["","<details>","<summary>查看模型直接回复</summary>","",
                      "```json",json.dumps(json.loads(replies[sid]),ensure_ascii=False,indent=2),"```","",
                      "</details>"])
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    content = render()
    SHEET.write_bytes(content.encode("utf-8"))
    print("\n".join(x for x in content.splitlines() if x.startswith("| 忽略")))
