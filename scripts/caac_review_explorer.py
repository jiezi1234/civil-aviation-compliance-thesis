"""Compile a self-contained, read-only inspection page from the scored development artifacts."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse

import caac_qa_benchmark as qa
import caac_qa_review_notes as notes
from caac_qa_benchmark import cp, gate, ox, read, sg, ensure

FILE = qa.SHEET.parent / "34-业务候选证据核验台.html"
TEMPLATE = Path(__file__).with_suffix(".html")


def key(e):
    return e["kind"],tuple(e["focus"])


def fields(e):
    return {k:e[k] for k in ox.FIELDS} if e is not None else None


def index_events(events):
    index = {key(e):e for e in events}
    ensure(len(events)==len(index),"Duplicate event")
    return index


def extract(view):
    data, tests = [], read(qa.RESULT)
    ensure(tests["graph_sha"]==gate.GRAPH_SHA, "Different graph")
    patches = {x["requirement"]:x for x in view.graph["changes"]}
    before = {x["sample_id"]:x for x in read(cp.pilot.OLD / "分阶段评分.json")["current"]}
    new = read(cp.typed.REPLIES)["samples"]
    samples = read(cp.pilot.direct.v.LABELS)["samples"]
    verified = Counter()
    assessed = notes.scan(view)
    ensure(assessed==read(notes.OUT), "Review notes changed")
    annotated = {x["sid"]:x for x in assessed["rows"]}
    for r in samples:
        sid,uid = r["sample_id"],r["unit_id"]
        row = view.source[uid]
        url = urlparse(row["url"])
        ensure(url.scheme=="https" and url.hostname in ("www.caac.gov.cn","caac.gov.cn"),"Unexpected URL")
        labels, baseline = index_events(r["reference"]), index_events(before[sid]["predicted"])
        typed = index_events(new[sid]["events"])
        original = {k:row[k] for k in ("title","label","body_text","unit_id","doc_version_id","page_start",
                                      "page_end","url","file_sha256","body_sha256","flags")}
        items = []
        for anchor in sorted(labels.keys()|baseline.keys(),key=lambda v:(v[1],v[0])):
            card = view.find(uid,*anchor)
            event = card["event"] if card else None
            expected = fields(labels.get(anchor))
            observed = fields(event)
            results = {}
            for k in ox.FIELDS:
                if expected and expected[k]:
                    results[k] = qa.compare(expected[k],observed[k] if observed else None)
                    verified[results[k]] += 1
                elif observed and observed[k]:
                    results[k] = "extra" if expected else "new_action"
                else:
                    results[k] = "blank"
            change = patches.get(card["id"]) if card else None
            items.append(dict(kind=anchor[0],focus=anchor[1], expected=expected, candidate=observed,
                              before=fields(baseline.get(anchor)), typed=fields(typed.get(anchor)), results=results,
                              id=card["id"] if card else None, issues=card["issues"] if card else [],
                              modal=event["modal"] if event else None, logic=event["logic"] if event else None,
                              cue=event["cue"] if event else None, change=bool(change),
                              qualifiers=card["qualifiers"] if card else [], held=card["held"] if card else [],
                              paths=card["evidence"] if card else {}))
        entry=annotated[sid]
        data.append(dict(sid=sid,source=original,items=items,review=entry["review"],
                         jump=entry["jump"],excerpt=entry["source"]["span"]))
    metrics = qa.summarize(verified)
    ensure(metrics==tests["metrics"]["preview"]["overall"], "Display differs from measurement")
    ensure(sum(bool(v["id"]) for d in data for v in d["items"])==len(view.cards),"Missing action")
    return dict(rows=data, metrics=metrics, candidates=len(view.cards))


def render(data):
    template = TEMPLATE.read_text(encoding="utf8")
    ensure(template.count("__CAAC34_DATA__")==1, "Missing data node")
    html = template.replace("__CAAC34_DATA__",sg.pack(data).replace("<",r"\u003c"))
    ensure(len(html.encode())<1_000_000, "Unexpected report size")
    return html


if __name__=="__main__":
    with closing(sg.readonly()) as conn:
        model = extract(gate.load(conn))
    FILE.write_bytes(render(model).encode())
    print(len(model["rows"]),model["metrics"],FILE.stat().st_size)
