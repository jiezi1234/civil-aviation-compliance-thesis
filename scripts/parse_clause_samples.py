"""第 04 篇的离线样例。仅对清单中选定的 HTML、PDF 页和附件进行结构验证。"""
import hashlib
import json
import re
from importlib.metadata import version
from pathlib import Path

from lxml import html
import opendataloader_pdf as pdf

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs/思路总结/数据集/附件/03-原始文档采集样本.jsonl"
RAW = ROOT / ".dev/caac-study-03"
OUT = ROOT / ".dev/study-04/result"
NUM = r"[一二三四五六七八九十百零〇]+"
ARTICLE = re.compile(rf"^(第{NUM}条)(?=\s|$)")
CHAPTER = re.compile(rf"^第{NUM}章(?=\s|$)")
ITEM = re.compile(rf"^（{NUM}）")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def source(code, filename):
    records = map(json.loads, MANIFEST.read_text(encoding="utf-8").splitlines())
    record = next(r for r in records if r["code"] == code)
    path = RAW / filename
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    artifact = next((a for a in record["artifacts"] if a["sha256"] == digest), None)
    check(artifact, f"原件与清单不符 {filename}")
    return path, dict(source_id=record["source_id"], sha256=digest,
                      url=artifact["url"], code=code)


def cn(n):
    digits = "零一二三四五六七八九"
    tens, units = divmod(n, 10)
    return (("" if tens == 1 else digits[tens]) + "十" if tens else "") + (
        digits[units] if units else "")


def clean(s):
    # 仅处理样本中可核对的排版空白，不改动单位、数字、符号或措辞。
    return re.sub(r"(?<=[\u4e00-\u9fff，。、）]) +(?=[\u4e00-\u9fff《“])", "", s.strip())


def clause(source_info, version_id, n, headings, fragments):
    """偏移以组装后的 body_text 为准。段落和原始块的粒度保持独立。"""
    check(fragments, f"空条款 {n}")
    text, spans = "", []
    for raw, loc, join in fragments:
        if text and not join:
            text += "\n"
        start = len(text)
        text += clean(raw)
        spans.append(dict(start=start, end=len(text), raw_text=raw, **loc))
    check(text.startswith(f"第{cn(n)}条"), f"条号不一致 {n}")
    check(not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd]", text), f"疑似乱码 {n}")
    return dict(doc_version_id=version_id, clause_version_id=f"{version_id}:A{n}",
                article_no=n, heading_path=headings, body_text=text,
                body_sha256=hashlib.sha256(text.encode()).hexdigest(),
                source_locator=dict(**source_info, spans=spans), review_status="pending")


def html_articles():
    path, src = source("CCAR-396-R4", "pub-33mobile.html")
    tree = html.fromstring(path.read_text(encoding="utf-8"))
    container = '//*[@id="liAll"]'
    ps = [p.text_content() for p in tree.xpath(container + "//p")]
    anchors = [i for i, s in enumerate(ps) if s.strip() == "民用航空安全信息管理规定"
               and i and "重新公布" in ps[i - 1]]
    check(len(anchors) == 1, "需人工区分修改决定与重公布正文")
    start = anchors[0]
    end = next(i for i in range(start, len(ps)) if ps[i].strip() == "附件：")
    fragments, result = [], []
    heading = None
    n = 0

    def flush():
        if fragments:
            result.append(clause(src, "FOD-03@2022-18", n, [heading], fragments))
            fragments.clear()

    for i in range(start + 1, end):
        line = ps[i].strip()
        if CHAPTER.match(line):
            flush()
            heading = line
        elif heading and line:
            match = ARTICLE.match(line)
            if match:
                flush()
                n += 1
                check(match[1] == f"第{cn(n)}条", f"缺条、错序或重复，段落 {i+1}")
            check(match or fragments, f"无法归属的段落 {i+1}")
            fragments.append((ps[i], {"xpath": f"({container}//p)[{i+1}]",
                                      "kind": "item" if ITEM.match(line) else "paragraph"}, False))
    flush()
    check(n == 45 and len(result) == 45 and len({r["heading_path"][0] for r in result}) == 8,
          "当前快照预期 8 章 45 条")
    return result, sum(s.count("第十四条") for s in ps)


def blocks(path, pages):
    folder = OUT / "blocks" / pages
    folder.mkdir(parents=True, exist_ok=True)
    pdf.convert(input_path=str(path), output_dir=str(folder), format="json",
                pages=pages, image_output="off", quiet=True)
    return json.loads((folder / f"{path.stem}.json").read_text(encoding="utf-8"))["kids"]


def pdf_range(src, kids, version_id, number, next_heading, headings):
    # 人工选定的页范围。只接合已核实的跨页续句，未识别的结构报错。
    begin = next(i for i, b in enumerate(kids)
                 if b.get("content", "").startswith(f"第{cn(number)}条 "))
    end = next(i for i in range(begin + 1, len(kids))
               if kids[i].get("content", "").startswith(next_heading))
    parts = []
    for b in kids[begin:end]:
        page, box = b["page number"], b["bounding box"]
        txt = b.get("content", "")
        offset = 1 if version_id.startswith("FOD-02") else 0
        folio = page - offset
        if box[3] < 100 and txt.strip() in (str(folio), f"— {folio} —"):
            continue
        check(txt and b["type"] in ("paragraph", "heading"), "需要人工复核 PDF 内容块")
        join = bool(parts and page != parts[-1][1]["page"])
        if join:
            check(parts[-1][0].endswith("，") and txt.startswith("应当立即通报"),
                  "未核实的跨页边界")
        parts.append((txt, dict(page=page, printed_page=folio, bbox=box,
                                block_id=b["id"], joins_previous=join), join))
    return clause(src, version_id, number, headings, parts)


def form_tables(path, src):
    data = blocks(path, "29-30")
    check(any(k.get("content") == "附件6" for k in data), "未识别确认表标题")
    tables = [k for k in data if k["type"] == "table"]
    shape = [(t["page number"], t["number of rows"], t["number of columns"]) for t in tables]
    check(shape == [(29, 23, 4), (30, 7, 5)], "表格结构发生变化，需人工复核")
    return dict(attachment_id="FOD-02@2022-10:APP-6", title="外来物损伤航空器信息确认表",
                source=src, pages=[29, 30], tables=tables, review_status="pending")


def dump_lines(name, rows):
    with (OUT / name).open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows, mentions = html_articles()
    ap, ap_src = source("AP-140-CA-2022-05", "pub-ap.pdf")
    kids = blocks(ap, "11-12")
    for n in (27, 28):
        rows.append(pdf_range(ap_src, kids, "FOD-02@2022-10", n, f"第{cn(n+1)}条 ", []))
    rule, rule_src = source("CCAR-139B", "pub-13.pdf")
    rows.append(pdf_range(rule_src, blocks(rule, "28-29"), "FOD-01@2025-5",
                          76, "第四节", ["第五章", "第三节 外来物损伤航空器事件确认和报告"]))
    form = form_tables(ap, ap_src)
    check(len(set(r["clause_version_id"] for r in rows)) == len(rows), "ID 冲突")
    for row in rows:
        for span in row["source_locator"]["spans"]:
            check(row["body_text"][span["start"]:span["end"]] == clean(span["raw_text"]),
                  "偏移回查失败")
    check("后，立即" not in rows[-3]["body_text"] and "后，应当立即通报" in rows[-3]["body_text"],
          "跨页续句错误")
    check("并由机场管理机构上传签字的《确认表》" in rows[-2]["body_text"], "上传责任文本异常")
    check("签订协议" in rows[-1]["body_text"], "第 76 条遗漏第二款")
    parent = rows[13]
    parts = parent["source_locator"]["spans"]
    check(len(parts) == 4 and all(p["kind"] == "item" for p in parts[1:]), "第 14 条结构异常")
    text = parent["body_text"]
    chunks = []
    for i, item in enumerate(parts[1:], 1):
        # 供检索的派生文本复用引导句。上下文和证据的偏移分别保留。
        chunks.append(dict(parent_id=parent["clause_version_id"], item=i,
                           chunk_id=parent["clause_version_id"] + f":I{i}",
                           context_offsets=[0, parts[0]["end"]],
                           evidence_offsets=[item["start"], item["end"]],
                           search_text=text[:parts[0]["end"]] + "\n" + text[item["start"]:item["end"]]))
    check(all(s in chunks[1]["search_text"] for s in ["12小时", "境内", "24小时", "境外"]),
          "期限和地域条件丢失")
    dump_lines("clauses.jsonl", rows)
    dump_lines("a14-chunks.jsonl", chunks)
    (OUT / "attachment-6.json").write_text(json.dumps(form, ensure_ascii=False), encoding="utf-8")
    print(f"OpenDataLoader {version('opendataloader-pdf')} | HTML 第十四条出现 {mentions} 次，"
          f"正文 45 条，PDF 选取 3 条，共 {len(rows)} 条。附件 6 分页保留两个表格。")
    print(OUT)


if __name__ == "__main__":
    main()
