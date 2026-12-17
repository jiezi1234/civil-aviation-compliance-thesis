"""Traceability sheet and coverage chart for the offline Q audit."""
from html import escape

import caac_readiness_audit as a

SHEET = a.p.KG/"31-方案A逐条损失与图谱核对.md"
FIG = a.p.KG.parent/"图源"/"31-01-正确关系从抽取到候选图.svg"
NAMES = dict(actors="执行主体", recipients="接收或被处理方", conditions="条件",
             exceptions="例外", materials="材料", times="时间")
STAGE = dict(action="动作未对齐", no_slot="角色轮无同一动作", dropped="选中后改变或暂缓",
             pending="模型待定", offered="候选齐但没选对", literal="缺候选，可原文补写",
             unselectable="缺候选且原文重名", withheld="全候选命中，未进图",
             kept="入选动作字段命中")
SOURCE = dict(whitespace="忽略空白后匹配",page_number="去页码后匹配",glyph_check="原页字形已核",
              unmatched="待查")


def display(t):
    return f"{t[2]} [{t[0]},{t[1]})".replace("|","｜").replace("\n"," ")


def sheet(z):
    g = z["graph"]
    omit = {(e["sample"],tuple(e["action"][1]),e["role"],tuple(e["term"])) for e in g["missing"]}
    lines = ["# 附件 31　方案 A 逐条损失与图谱核对","",
             "[正文](../31-方案A全量建图问题诊断.md)　·　[原文及预测明细](./28-第四轮逐条对照.md)　·　"
             "[完整诊断](../../../../data/caac/readiness-audit-v1/方案A诊断.json)","",
             "全部命中按同一条文内的动作类别、原文区间、角色类型和角色区间核对。"
             "表中可查指候选 JSON 中有相应端点、关系及证据，或动作节点上有相应时间属性。"
             "没有执行线上问答。","","## 按样本核对","",
             "| 样本 | 源文核验 | 参考关系 | 角色轮直接命中 | 全候选命中 | 入选动作字段命中 | 图结构可查命中 |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for sid,s in z["cases"].items():
        direct = sum(x["chosen"] for x in s["trace"])
        kept = s["disposition"].get("kept",0)
        current = kept+s["disposition"].get("withheld",0)
        visible = g["per_sample"][sid]["relation"]["tp"]
        lines.append(f'| {sid} | {SOURCE[s["source"]]} | {len(s["trace"])} | {direct} | {current} | {kept} | {visible} |')
    lines.extend(["","## 角色字段到实际边与属性的差异","",
                  "以下字段在入选动作的六类角色记录中可见，在候选子图的对应边或时间属性中未找到。"
                  "这不代表三项都与参考匹配，只有其中一项减少了正确命中。","",
                  "| 样本 | 动作 | 角色 | 未投影片段 |","| --- | --- | --- | --- |"])
    for e in g["missing"]:
        lines.append(f'| {e["sample"]} | {display(e["action"][1])} | {NAMES[e["role"]]} | {display(e["term"])} |')
    lines.extend(["","## 228 条参考关系的处理记录","",
                  "位置从 0 开始，左闭右开。前两列“提供”分别检查角色模型输入中的动作和词项清单，不检查建议用途。"
                  "“选中”要求两端位置、动作类型与角色均一致。动作后续发生改写时，不把原有位置算作提前提供。"
                  "处置是同一位置上的程序记录，不表示该规则一定出错。"])
    for sid,s in z["cases"].items():
        lines.extend(["",f'### {sid}　{s["title"]}　{s["label"]}',"",
                      "| 动作 | 角色 | 参考词项 | 提供动作 | 提供词项 | 选中 | 最后状态 | 同位置处置 |",
                      "| --- | --- | --- | --- | --- | --- | --- | --- |"])
        for r in s["trace"]:
            decisions = "、".join(sorted({x["role"]+" / "+x["reason"] for x in r["decisions"]})) or "—"
            status = STAGE[r["stage"]]
            if (sid,tuple(r["head"][1]),r["field"],tuple(r["term"])) in omit:
                status += "，未投影"
            cells = [display(r["head"][1]),NAMES[r["field"]],display(r["term"]),
                     *["是" if r[k] else "否" for k in ("provided","offered","chosen")],status,decisions]
            lines.append("| "+" | ".join(cells)+" |")
    lines.extend(["","## 跨来源相同正文","",
                  "按条文原文 SHA-256 分组，保留各发布来源和文件版本。以下仅列重合数最多的十组文件。"
                  "重复文字可能来自多次发布或修订，不据此断定适用版本。","",
                  "| 完全相同的条文数 | 文件版本及条数 |","| ---: | --- |"])
    for pair in z["corpus"]["duplicates"]["common"][:10]:
        docs = "<br>".join(f'{d["title"]}（{d["n"]} 条）　{d["version"]}' for d in pair["versions"])
        lines.append(f'| {pair["n"]} | {docs} |')
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def figure(z):
    ink,sub,line,orange,teal = "#142F45","#465F73","#E3EAF0","#AA501C","#007A6A"
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1150" height="694" viewBox="0 0 1150 694">',
             '<title>方案 A 的参考关系覆盖与漏项定位</title>',
             '<rect width="1150" height="694" fill="white"/>',
             '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif">']
    def box(x,y,w,h,fill,radius=3):
        parts.append(f'<rect x="{x}" y="{y}" width="{w:.2f}" height="{h}" rx="{radius}" fill="{fill}"/>')
    def label(x,y,txt,size=17,weight=400,color=ink,anchor="start"):
        parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
                     f'fill="{color}" text-anchor="{anchor}">{escape(txt)}</text>')
    s = z["stages"]
    total = sum(s.values())
    recovered = s["kept"]+s["withheld"]
    projected = z["graph"]["scores"]["relation"]["tp"]
    label(42,50,"方案 A 的正确关系保留了多少",30,700)
    label(43,85,f"第四轮 24 条样本　/　按同一组 {total} 条参考关系核对，横条表示召回率",18,400,sub)
    for j,(key,n,remark) in enumerate([
            ("参考预标注",total,"完整分母"),
            ("全候选命中",recovered,f"缺少 {total-recovered} 条"),
            ("入选动作的字段命中",s["kept"],f"再少 {s['withheld']} 条"),
            ("图中可查命中",projected,f"再少 {s['kept']-projected} 条")]):
        y = 125+55*j
        label(44,y+17,key,19,600)
        box(262,y,570,21,line)
        box(262,y,570*n/total,21,[sub,"#2F5A82","#277887",teal][j])
        label(888,y+18,str(n),21,700,ink,"end")
        label(985,y+18,f"{n/total:.1%}",18,600,ink,"end")
        label(1102,y+17,remark,16,500,sub if not j else orange,"end")
    box(40,345,1065,1,line,0)
    label(42,390,f"全候选漏掉的 {total-recovered} 条，分别卡在哪一步",23,700)
    values = [("最终动作未对齐",s["action"]),("动作后来才改对或未送入角色轮",s["no_slot"]),
              ("角色模型没选到，且原文词项未列出",s["literal"]+s["unselectable"]),
              ("动作和词项都有，未选对关联",s["offered"]),("已选对，后处理改变或暂缓",s["dropped"])]
    a.require(sum(v for _,v in values)==total-recovered,"Chart drift")
    for i,(text,count) in enumerate(values):
        y=420+i*42
        label(44,y+14,text,17)
        box(385,y,560,16,"#F3EDE8")
        box(385,y,560*count/max(40,max(n for _,n in values)),16,orange)
        label(1000,y+15,str(count),20,700,ink,"end")
        label(1103,y+15,f"{count/(total-recovered):.1%}",17,500,sub,"end")
    label(42,661,"下方各项按处理记录互斥计数，最长刻度为 40 条。原文边界差异也会导致严格匹配失败。",16,400,sub)
    parts.append("</g></svg>")
    FIG.write_bytes(("\n".join(parts)+"\n").encode("utf8"))


if __name__=="__main__":
    z = a.read(a.FILE)
    sheet(z)
    figure(z)
    print(SHEET.name,FIG.name)
