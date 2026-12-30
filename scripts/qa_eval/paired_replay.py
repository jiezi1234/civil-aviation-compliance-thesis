"""Recheck the archived paired study offline. No API credentials or external model required."""
import argparse
import json
from pathlib import Path

from . import paired_drill, paired_graph, paired_originals, paired_probe
from .paired_analysis import paired
from .paired_data import PRIVATE, fixed, read_blocks, texts
from .paired_page import render
from .paired_protocol import REPORT
from .paired_score import score
from .protocol import check, load, sha

RAW = (".gitattributes","cases.json","extra.json","rubric.md","prior.json","isolation.json","freeze.json",
       "before.jsonl","after.jsonl","graph.json","review.json","articles.json","originals.json",
       "page-notes.json","drill.json","drill-before.jsonl","drill-after.jsonl","probe.json")
DERIVED = ("metrics.json","scores.json","逐题核对.html")
MANIFEST = REPORT/"sha256.json"


def encode(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,allow_nan=False,indent=2)+"\n"


def files():
    digests={}
    for name in RAW:
        text=(REPORT/name).read_text("utf8")
        check(not PRIVATE.search(text),"Private field in "+name)
        digests[name]=sha(text)
    return digests


def compute(*, pages=False, probe=False):
    data, parts, cases = fixed()
    _, runs, times = read_blocks()
    rows, originals = texts(cases,runs)
    notes = load(REPORT/"page-notes.json")
    audit = paired_originals.audit(rows,originals,cases,notes)
    if pages:
        check(texts(cases,runs,True)==(rows,originals), "Archive page check failed")
        check(paired_originals.align(rows,originals,cases)==notes, "Page difference drift")
    observed = load(REPORT/"probe.json")
    route = paired_probe.audit(observed,cases,runs,data["freeze"])
    if probe:
        check(paired_probe.probe(cases,runs,data["freeze"])==observed,"Router result changed")
    reviews = load(REPORT/"review.json")
    scores, metrics = score(cases,runs,rows,reviews)
    structure = paired_graph.verify(cases,rows,load(REPORT/"graph.json"))
    pair = paired(cases,runs,scores,structure,data["isolation"])
    drills = paired_drill.verify(parts,data["freeze"],rows,cases)
    stats = dict(paired=pair, metrics=metrics, drill=drills, structure=structure, blocks=times,
                 page_audit=audit, routing_probe=route)
    html = render(cases,parts,rows,runs,scores,reviews,stats,data["isolation"]["tiers"],structure)
    return stats, scores, html


def emit(*, build=False, pages=False, probe=False):
    raw=files()
    if not build or MANIFEST.exists():
        check(load(MANIFEST)["inputs"]==raw,"Recorded inputs changed")
    stats,scores,html=compute(pages=pages,probe=probe)
    payloads=dict(zip(DERIVED,[encode(stats),encode(scores),html],strict=True))
    folder=Path(__file__).parent
    code={p.name:sha(p.read_text("utf8")) for p in sorted(folder.glob("paired_*"))
          if p.suffix in {".py",".html"}}
    code["review.html"]=sha((folder/"review.html").read_text("utf8"))
    manifest=dict(inputs=raw,outputs={k:sha(v) for k,v in payloads.items()},analysis=code)
    payloads[MANIFEST.name]=encode(manifest)
    for name,text in payloads.items():
        p=REPORT/name
        check(not PRIVATE.search(text),"Unsafe export")
        if build:
            p.write_text(text,encoding="utf8",newline="\n")
        else:
            check(p.read_text("utf8")==text,"Regenerated output disagrees with "+name)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_mutually_exclusive_group()
    sub.add_argument("--verify",action="store_true",help="Default. Compare every derived artifact.")
    sub.add_argument("--build",action="store_true",help="Write only the derived outputs from unchanged inputs.")
    parser.add_argument("--pages",action="store_true",help="Also read local source files with PyMuPDF.")
    parser.add_argument("--probe",action="store_true",help="Also rerun the local clarification router.")
    args=parser.parse_args()
    result=emit(build=args.build,pages=args.pages,probe=args.probe)
    for key in ("main","stress"):
        r=result["paired"]["compare"][key]
        print(key,r["baseline"],"->",r["current"],"/",r["n"],"p =",r["p_exact"])
    print(len(result["blocks"]), "blocks verified.", result["page_audit"])


if __name__=="__main__":
    main()
