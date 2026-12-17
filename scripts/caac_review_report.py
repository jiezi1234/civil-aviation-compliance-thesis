"""Readable fourth-panel comparison and a chart with the original scores."""
from html import escape
import json

import caac_fourth_report as display
import caac_review_decode as extra

score = extra.score
c = score.c
SHEET = c.p.KG/"30-方案C复核逐条对照.md"
FIG = c.p.KG.parent/"图源"/"30-01-三种抽取方案对照.svg"
VERSIONS = ("A","B","C","flagged_only","verified","expanded")


def pct(v):
    return f"{100*v:.2f}%" if v is not None else "无分母"


def report(data, supplement, records):
    original = c.load(c.v.OUT/"分阶段评分.json")["current"]
    direct = c.load(c.sc.RESULT)["rows"]
    panels = c.load(c.v.PANEL)["samples"]
    stages = dict(data["rows"],A=original,B=direct,expanded=supplement["rows"]["expanded"])
    lines = ["# 附件 30　方案 C 复核逐条对照","",
             "[正文](../30-方案C语义抽取与模型复核验证.md)　·　"
             "[第四轮原文及参考](./28-第四轮逐条对照.md)　·　[初稿与 A 的对照](./29-直接抽取逐条对照.md)　·　"
             "[程序定位及复核回复](../../../../data/caac/llm-review-v1/证据定位与复核记录.json)","",
             "A 为原混合方案，B 为模型直接抽取，C 为全部条文复核。按标记复核和只取通过程序核验的事件均由同批记录离线计算。"
             "编号还原使用事后补充的解析器，各列均按全部参考计分。","","## 各条角色关系 F1","",
             "| 样本 | 初稿有疑点 | A | B | C | 按标记复核 | C 仅通过核验 | 编号还原 | C 完整事件命中 |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for i,s in enumerate(panels):
        scores = [pct(stages[k][i]["scores"]["relation"]["f1"]) for k in VERSIONS]
        c.require(s["sample_id"]==records[i]["sample_id"], "Unpaired table")
        passed = stages["C"][i]["scores"]["complete"]["tp"]
        lines.append("| "+" | ".join([s["sample_id"],"是" if records[i]["flagged"] else "否",*scores,str(passed)])+" |")
    lines.extend(["","## 专项检查","",
                  "| 样本 | 检查 | A | B | C | 按标记复核 | C 仅通过核验 | 编号还原 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"])
    probes = dict(data["probes"],expanded=supplement["probes"]["expanded"])
    for checks in zip(*(probes[k] for k in VERSIONS), strict=True):
        c.require(len({(x["sample"],x["desc"]) for x in checks})==1,"Mismatched probe")
        fields = [checks[0]["sample"],checks[0]["desc"],*["通过" if x["passed"] else "未通过" for x in checks]]
        lines.append("| "+" | ".join(fields)+" |")
    lines.extend(["","## 初稿、复核与证据","",
                  "区间从 0 开始，左闭右开。每项三联数字依次为命中、误报和漏项。"
                  "原始回复中的 @ 编号只在本条有效。标准解析按完整编号定位，编号还原另外检查嵌入字符串的编号。"
                  "初稿和复核后的疑点按事件顺序列出，空数组表示该事件通过程序检查。"])
    for i,(s,rec) in enumerate(zip(panels,records,strict=True)):
        seg, = s["job"]["targets"]
        sid = s["sample_id"]
        lines.extend(["",f'### {sid}　{seg["title"]}',"",*["> "+t for t in seg["text"].splitlines()],"",
                      "| 方案 | 动作 | 角色关系 | 完整事件 |","| --- | ---: | ---: | ---: |"])
        for k,title in zip(VERSIONS,("A","B","C","按标记复核","C 仅通过核验","编号还原"),strict=True):
            metrics = stages[k][i]["scores"]
            lines.append("| "+" | ".join([title,*[display.metrics(metrics[q]) for q in score.METRICS]])+" |")
        lines.extend(["","| 阶段 | 动作 | 角色与证据 |","| --- | --- | --- |"])
        for k in ("B","C"):
            for e in stages[k][i]["predicted"]:
                lines.append("| "+k+" | "+e["kind"]+"·"+display.old.show(e["focus"])+" | "+display.show(e)+" |")
        details = {"初稿疑点":rec["input_alerts"],"编号及邻文":rec["choices"],
                   "原始复核回复":json.loads(rec["reply"]["reply"]) if rec["reply"]["reply"] else None,
                   "复核后疑点":rec["review"]["alerts"],"补充解析":supplement["log"][sid]}
        lines.extend(["","<details>","<summary>查看证据编号、复核原文和解析记录</summary>","",
                      "```json",json.dumps(details,ensure_ascii=False,indent=2),"```","","</details>"])
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def chart(data):
    ink, gray, line = "#152F48","#45637B","#DFE8EF"
    colors = ["#285686","#926035","#007B72"]
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1150" height="694" viewBox="0 0 1150 694">',
             '<title>同一批条文下三种抽取方案的 F1 和模型费用</title>',
             '<rect width="1150" height="694" fill="white"/>',
             '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif">']
    def rect(x,y,w,h,fill,radius=0):
        parts.append(f'<rect x="{x}" y="{y}" width="{w:.2f}" height="{h}" rx="{radius}" fill="{fill}"/>')
    def label(x,y,txt,size=17,weight=400,color=ink,anchor="start"):
        parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
                     f'fill="{color}" text-anchor="{anchor}">{escape(txt)}</text>')
    label(42,53,"同一批条文下，三种抽取方案的表现",30,700)
    label(43,91,"24 份文件   /   87 个参考动作   /   228 条参考角色关系   /   严格匹配微平均 F1",18,400,gray)
    for i,txt in enumerate(("A　现有混合方案","B　模型直接抽取","C　直接抽取后逐条复核")):
        x = 46+323*i
        rect(x,122,17,17,colors[i],3)
        label(x+27,138,txt,18,600,colors[i])
    for tick in range(0,101,20):
        x = 220+8.6*tick
        label(x,185,str(tick)+"%",15,400,gray,"middle")
        rect(x,200,1,314,line)
    for j,(k,title) in enumerate(zip(score.METRICS,("动作","角色关系","完整事件"))):
        y = 205+112*j
        label(45,y+49,title,21,700)
        for i,ver in enumerate("ABC"):
            total = data["stats"][ver][k]["f1"]
            rect(220,y+i*28,860*total,18,colors[i],3)
            label(231+860*total,y+15+i*28,pct(total),16,700,colors[i])
    rect(35,537,1080,85,"#F0F5F8",9)
    usage = data["usage"]
    amounts = [usage["A"]["peak_yuan"],usage["B"]["peak_yuan"],usage["full_peak_yuan"]]
    n = [usage[k]["calls"] for k in ("A","B","review")]
    for i,(count,amount) in enumerate(zip((n[0],n[1],n[1]+n[2]),amounts)):
        x = 54+i*356
        label(x,570,"ABC"[i]+"   "+str(count)+" 次调用",17,600,colors[i])
        label(x,600,f"估算 {amount:.4f} 元",20,700)
    label(42,659,"C 的成本含复用的 B 初稿。图中保留未通过证据核验的预测，不含事后补充的编号还原。",16,400,gray)
    parts.append("</g></svg>")
    FIG.write_bytes(("\n".join(parts)+"\n").encode("utf8"))


if __name__=="__main__":
    main, more = c.load(score.RESULT), c.load(extra.SUPPLEMENT)
    c.require(main["lock"]==more["lock"]==c.p.sha(c.LOCK.read_bytes()) and
              main["ledger"]==more["ledger"]==c.p.sha(c.DB.read_bytes()),"Wrong inputs")
    report(main, more, c.load(score.AUDIT))
    chart(main)
    print(SHEET.name, FIG.name)
