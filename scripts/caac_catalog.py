"""采集中国民航局四栏公开目录，保留快照、原地址和元数据图。"""
import argparse
from collections import Counter
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import re
from time import sleep
from urllib.parse import urlsplit
from urllib.request import urlopen
from xml.etree import ElementTree as ET

from lxml import html

ROOT = Path(__file__).resolve().parents[1]
COLUMNS = {
    "FLFG": ("法律法规", 211383, "&fl=12"),
    "MHGZ": ("民航规章", 269689, ""),
    "GFXWJ": ("规范性文件", 238066, "&fl=14"),
    "BZGF": ("标准规范", 211383, "&fl=15"),
}
PAGE_SIZE = 100


def page_url(column, page):
    _, channel, flag = COLUMNS[column]
    return (f"https://www.caac.gov.cn/was5/web/search?page={page}"
            f"&channelid={channel}{flag}&perpage={PAGE_SIZE}")


def read_page(raw, column, page, snapshot):
    text = raw.decode("utf-8-sig")
    pages = int(re.search(r"共\s*(\d+)\s*页", text)[1])
    doc = html.fromstring(text)
    rows = []
    for tr in doc.xpath("//tr[td/a[@href]]"):
        cells = [td.text_content().strip() for td in tr.findall("td")]
        meta = [li.text_content().strip() for li in tr.xpath(".//li")]
        link = tr.xpath("./td/a[@href]")[0]
        address = urlsplit(link.get("href").strip())
        number = int(cells[0])
        expected = (page - 1) * PAGE_SIZE + len(rows) + 1
        if number != expected or address.hostname != "www.caac.gov.cn":
            raise ValueError(f"{column} page {page}: unexpected record {number}")
        match = re.fullmatch(r"/XXGK/XXGK/([A-Z0-9]+)/.+/t(\d+_\d+)\.html", address.path)
        if not match:
            raise ValueError(f"Unexpected publication URL {address.path}")
        if not meta[0].startswith("办文单位：") or not link.text_content().strip():
            raise ValueError(f"{column} {number}: incomplete metadata")
        listed = meta[1].split("：")[-1] if column == "MHGZ" else cells[-3]
        rows.append({
            "source_id": f"caac-{match[1].lower()}-{match[2]}",
            "publication_section": match[1],
            "column": column, "catalog_snapshot": snapshot, "catalog_row": number,
            "title": link.text_content().strip(),
            "publication_url": "https://www.caac.gov.cn" + address.path,
            "office": meta[0].split("：", 1)[1].strip() or None,
            "listed_date": datetime.strptime(listed, "%Y年%m月%d日").date().isoformat(),
            "drafted_date": (datetime.strptime(cells[2], "%Y年%m月%d日").date().isoformat()
                             if column == "GFXWJ" and cells[2] else None),
            "catalog_code": cells[-2] or None,
            "catalog_status": cells[-1] or None,
            "catalog_url": page_url(column, page),
        })
    if not rows or page > pages or (page < pages and len(rows) != PAGE_SIZE):
        raise ValueError(f"{column} page {page}: invalid page size {len(rows)}")
    return pages, rows


def collect(folder, snapshot, offline):
    records, sources = [], []
    for column in COLUMNS:
        pages = None
        page = 1
        while pages is None or page <= pages:
            path = folder / f"{column}-{page}.html"
            url = page_url(column, page)
            if not path.exists():
                if offline or snapshot != date.today().isoformat():
                    raise FileNotFoundError(f"Missing snapshot page {path}")
                for attempt in range(3):
                    sleep(0.8 * 2 ** attempt)
                    try:
                        with urlopen(url, timeout=25) as response:
                            data = response.read()
                        read_page(data, column, page, snapshot)
                        path.write_bytes(data)
                        break
                    except OSError:
                        if attempt == 2:
                            raise
            data = path.read_bytes()
            count, rows = read_page(data, column, page, snapshot)
            if pages is not None and pages != count:
                raise ValueError(f"Page count changed for {column}. Recheck snapshot.")
            pages = count
            sources.append({"page": path.name, "url": url, "count": len(rows),
                            "sha256": hashlib.sha256(data).hexdigest()})
            records.extend(rows)
            page += 1
    for key in ["source_id", "publication_url"]:
        if len({r[key] for r in records}) != len(records):
            raise ValueError(f"Repeated {key}. Review page boundaries before export.")
    return records, sources


def write_graph(records, path, evidence=None):
    """Keep registry metadata separate from source-backed links and retrieval hints."""
    graphml = ET.Element("graphml", xmlns="http://graphml.graphdrawing.org/xmlns")
    edge_keys = ("relation", "evidence_url", "locator", "note", "origin", "second_url")
    for key in ("kind", "label", "url", "code", "listed_date", "status", *edge_keys):
        ET.SubElement(graphml, "key", {"id": key, "for": "edge" if key in edge_keys else "node",
                                       "attr.name": key, "attr.type": "string"})
    graph = ET.SubElement(graphml, "graph", edgedefault="directed")
    nodes, edges = Counter(), Counter()
    seen = set()

    def node(uid, kind, label, **extra):
        if uid not in seen:
            seen.add(uid)
            el = ET.SubElement(graph, "node", id=uid)
            for k, v in {"kind": kind, "label": label, **extra}.items():
                if v:
                    ET.SubElement(el, "data", key=k).text = v
            nodes[kind] += 1

    def edge(source, target, relation, **details):
        if source not in seen or target not in seen:
            raise ValueError(f"Unknown edge endpoint: {source}, {target}")
        el = ET.SubElement(graph, "edge", source=source, target=target)
        ET.SubElement(el, "data", key="relation").text = relation
        for k, v in details.items():
            if k not in edge_keys:
                raise ValueError(f"Unknown edge field {k}")
            ET.SubElement(el, "data", key=k).text = v
        edges[relation] += 1

    for r in records:
        uid, col, office = r["source_id"], r["column"], r["office"]
        node(uid, "Publication", r["title"], url=r["publication_url"],
             code=r["catalog_code"], listed_date=r["listed_date"], status=r["catalog_status"])
        node(col, "Column", COLUMNS[col][0])
        loc = {"evidence_url": r["catalog_url"], "locator": str(r["catalog_row"]), "origin": "catalog"}
        edge(uid, col, "LISTED_IN", **loc)
        if office:
            office_id = "office-" + hashlib.sha256(office.encode()).hexdigest()[:16]
            node(office_id, "Office", office)
            edge(uid, office_id, "HANDLED_BY", **loc)
    if evidence:
        for item in evidence["nodes"]:
            node(**item)
        for item in evidence["edges"]:
            if not all(item.get(k) for k in ("evidence_url", "locator", "origin")):
                raise ValueError("Missing evidence")
            edge(**item)
    ET.indent(graphml)
    ET.ElementTree(graphml).write(path, encoding="utf-8", xml_declaration=True)
    return {"nodes": nodes, "edges": edges}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--offline", action="store_true", help="仅使用已缓存的目录页面")
    parser.add_argument("--evidence", type=Path, help="已核对的引用和单独标记的检索样例 JSON")
    args = parser.parse_args()
    snapshot = args.date.isoformat()
    folder = ROOT / ".dev" / "caac-plan-c" / snapshot
    folder.mkdir(parents=True, exist_ok=True)
    records, pages = collect(folder, snapshot, args.offline)
    evidence = json.loads(args.evidence.read_text(encoding="utf-8")) if args.evidence else None
    if evidence and evidence["snapshot"] != snapshot:
        raise ValueError("Evidence and catalog snapshot dates differ")
    report = {
        "snapshot": snapshot,
        "columns": {col: Counter(r["catalog_status"] for r in records if r["column"] == col)
                    for col in COLUMNS},
        "total": len(records),
        "graph": write_graph(records, folder / "catalog.graphml", evidence),
        "pages": pages,
    }
    with (folder / "catalog.jsonl").open("w", encoding="utf-8", newline="\n") as out:
        for r in records:
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
    (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    print(folder)
    print(json.dumps({k: v for k, v in report.items() if k != "pages"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
