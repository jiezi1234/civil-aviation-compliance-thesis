"""Offline carrier adapter for the registered test. Never modify the production source graph."""
from contextlib import contextmanager, closing
import re
import sqlite3

import pymupdf
from lxml import html
import caac_whole_pipeline as pipe
from caac_general_lock import ROOT, ctx, sg, ensure, validate

STUDY = "3ea8ce745c7d9cbdcfe3cff5c028805473262ef88954ef0293437ac5627aadcc"
INDEX = ROOT / "02-来源登记.json"
INDEX_SHA = "719f29d6e9d357e64e9206ad5db66f631687ece4f14d8df854d1f33a478d04bc"
RAW = ROOT / "候选原件"
PAGES = ROOT / "发布页"
BUREAU = "地区管理局"
OTHER = "其他政府部门"
LABEL = re.compile(r"^(第[一二三四五六七八九十百]+条)")
CHAPTER = re.compile(r"^(第[一二三四五六七八九十]+[章节])")
PAGE = re.compile(r"(?:[-—－–─]*\d{1,3}[-—－–─]*|[-—－–─]+)$")
# Page indices on the carrier, not printed numbers. Only include the first independent instrument.
ENDS = dict(db3=14, db4=7, db6=12, hb5=5, hb7=6, hb8=13, hd1=8, hd4=15, hd7=14,
            xb1=19, xb2=5, xb3=11, xb6=16, xj1=7, xj4=6)
SKIP = {
    **dict.fromkeys(["hd3", "hd5", "hb3", "xb4"], "无可用文本层"),
    **dict.fromkeys(["db2", "db5", "hd2", "hd8", "hb2"], "无连续条式正文"),
    "hb1": "正文与裁量表混排", "hb6": "正文条号不连续且有识别错误",
    "g4": "与同名文件有版本关联，保留网页载体", "g10": "逐页带有重复规章刊头",
    "d7": "同名另载", "g13": "重复来源",
}
# Intentionally ignore the printed last article without the next clause anchor in the main test.


def compact(text):
    return re.sub(r"[\s\u200b\ufeff]+", "", text)


def manifest():
    validate(STUDY)
    ensure(sg.file_sha(INDEX) == INDEX_SHA, "Source manifest changed")
    obj = ctx.read(INDEX)
    defined = set()
    for fid, p in obj["catalogs"].items():
        ensure(sg.file_sha(PAGES / (fid+".html")) == p["sha"], "Homepage snapshot drift")
    for key, x in obj["items"].items():
        if x.get("unavailable"):
            continue
        f = RAW / x["file"]
        ensure(f.stem == key and f.parent == RAW and sg.file_sha(f) == x["sha"], "Carrier drift " + key)
        defined.add(f.name)
        if x.get("page_sha"):
            page = PAGES / x["page_file"]
            ensure(sg.file_sha(page) == x["page_sha"], "Publication page changed")
    ensure(defined == {p.name for p in RAW.iterdir() if p.is_file()}, "Unexpected raw file")
    return obj["items"]


def html_lines(blob):
    try:
        source = blob.decode("utf-8-sig")
    except UnicodeDecodeError:
        source = blob.decode("gb18030")
    page = html.fromstring(source)
    for node in page.xpath("//script|//noscript|//style|//template"):
        node.drop_tree()
    for node in page.xpath("//p|//br|//div|//li|//h1|//h2|//h3|//h4|//tr"):
        node.tail = "\n" + (node.tail or "")
        if node.tag != "br":
            node.text = "\n" + (node.text or "")
    yield from ((None, compact(s)) for s in page.text_content().splitlines() if compact(s))


def lines(key, carrier):
    path = RAW / carrier["file"]
    if path.suffix == ".pdf":
        with pymupdf.open(path) as pdf:
            for i, page in enumerate(pdf, 1):
                if i > ENDS.get(key, len(pdf)):
                    break
                for line in page.get_text().splitlines():
                    text = compact(line)
                    if text and not PAGE.fullmatch(text):
                        yield i, text
    else:
        yield from html_lines(path.read_bytes())


def extract(key, carrier):
    """Concatenate only physical line wraps. Keep every contiguous row and page for verification."""
    rows, heading, chapter = [], [], None
    all_lines = list(lines(key, carrier))
    for idx, (page, text) in enumerate(all_lines):
        if CHAPTER.match(text) or re.fullmatch("【[^】]{2,15}】",text):
            m = CHAPTER.match(text)
            chapter = m[1] if m else text
            heading = [text]
            continue
        if heading and text in ("总则", "附则", "法律责任", "监督管理"):
            heading.append(text)
            continue
        m = LABEL.match(text)
        n = ctx.number(m[1]) if m else None
        if n == len(rows) + 1:
            heading.clear()
            rows.append(dict(label=m[1], heading_path=chapter, line=idx, fragments=[]))
        elif not rows or heading:
            continue
        rows[-1]["fragments"].append([idx, page, text])
    # Only return articles with a following anchor. Keep locations for independent reconstruction.
    result = []
    for index, row in enumerate(rows[:-1], 1):
        parts = row.pop("fragments")
        text = "".join(p[2] for p in parts)
        ensure(text.startswith(row["label"]) and all(v[0] == row["line"]+j for j,v in enumerate(parts)),
               "Non-contiguous evidence " + key)
        trace = dict(first_line=parts[0][0], end_line=parts[-1][0]+1, following_label=rows[index]["label"],
                     following_line=rows[index]["line"], page_start=parts[0][1], page_end=parts[-1][1])
        docid = "ext-" + key + ":F001:" + carrier["sha"][:12]
        result.append(dict(unit_id=docid + ":U%05d" % index, doc_version_id=docid, source_id="ext-"+key,
                           label=row["label"], body_text=text, body_sha256=sg.digest(text),
                           heading_path=row["heading_path"], index=index, trace=trace))
    return result


def collect():
    catalog = manifest()
    papers, rows, status = {}, {}, {}
    for key, p in sorted(catalog.items()):
        if p.get("unavailable"):
            status[key] = "未能获取合格原件"
        elif key in SKIP:
            status[key] = SKIP[key]
        elif len(articles := extract(key, p)) < 3:
            status[key] = "连续条号不足"
        else:
            rows[key] = articles
            papers[key] = p
            status[key] = "已解析"
    return papers, rows, status


@contextmanager
def repository(papers, rows):
    """Use a disposable copy of the baseline schema with an isolated raw directory."""
    old = sg.RAW
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(sg.SCHEMA)
        db.row_factory = sqlite3.Row
        for key, articles in rows.items():
            p = papers[key]
            head = articles[0]
            db.execute("INSERT INTO publication VALUES (?,?,?,?,?,?)",
                       (head["source_id"], p["name"], p["channel"], None, None, p["page"]))
            db.execute("INSERT INTO carrier VALUES (?,?,?,?,?,?)",
                       (head["doc_version_id"], head["source_id"],p["sha"], p["file"], p["url"], None))
            for row in articles:
                trace = row["trace"]
                db.execute("INSERT INTO clause VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (row["unit_id"], row["doc_version_id"], row["label"], row["heading_path"],
                            row["body_text"], row["body_sha256"], trace["page_start"],trace["page_end"],
                            "", "pending", sg.pack(trace)))
        db.commit()
        sg.check_db(db)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        try:
            sg.RAW = RAW
            yield db
        finally:
            sg.RAW = old


def packet(db, uid):
    row = sg.get_clause(db, uid)
    base = ctx.case(db, row)
    if sg.CITE.search(row["body_text"]):
        return pipe.references.restrict(base, pipe.references.get(db, row))
    return base


if __name__ == "__main__":
    papers, rows, status = collect()
    print(len(papers), sum(map(len,rows.values())))
    print(" ".join(k+"="+str(len(r)) for k, r in rows.items()))
    print([k for k, v in status.items() if v == "连续条号不足"])
    print("bad_last", {k:sum(not r["body_text"].endswith(("。","！","）","”")) for r in a) for k,a in rows.items()
                       if any(not r["body_text"].endswith(("。","！","）","”")) for r in a)})
