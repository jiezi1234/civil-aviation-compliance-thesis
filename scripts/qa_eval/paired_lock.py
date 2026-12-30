"""Check full logged exposure, pre-index text and protected families before locking paired live work."""
import argparse
from collections import Counter
from contextlib import closing
import re

import caac_holdout as ho
import caac_source_graph as sg
from caac_qa_reserve import near
from qa_dev.corpus import RESERVE
from qa_dev.cross_index import eligible
from .freeze import validate
from .paired_protocol import BUDGET, COMMITS, REPORT, design, order
from .paired_run import instrument_hashes
from .protocol import (ROOT, ARCHIVE, EXPECTED, check, fingerprint, load, norm, now, save_new, sha)

RUNTIME = {"before":"c679879952f817e13539ae881e7033116503f4c0a04f51016a17a741582bcbb3",
           "after":"8558cbe47a625464f761e7f2e05314cc186ef9eb7f22029ccddaf398e1888064"}


def clean(s):
    return re.sub(r"[\W_]", "", norm(s)).lower()


def cited(c):
    return c["sources"] + ([c["alternative"]] if c.get("alternative") else [])


def history(rows, manifest):
    docs = {r["doc_version_id"]: r for r in rows.values()}
    ids, texts, names = set(), [], []
    prior = load(ARCHIVE/"freeze.json")["isolation"]
    check(len(manifest)==232, "Expected the locked QA inventory")
    for k,h in manifest.items():
        p = (ROOT/k).resolve()
        check(p.is_relative_to(ROOT) and p.suffix in {".html",".md",".json",".jsonl",".js",".py"},
              "Invalid archive source")
        s = p.read_text("utf-8-sig")
        check(sha(s)==h, "Prior exposure file changed: "+k)
        ids.update(re.findall(r"caac-[a-z]+-[\d_]+:[\w.-]+:[a-f0-9]+:U\d+",s))
        names.append(s)
        texts.append(clean(s))
    earlier = "\n".join(names)
    sources = set(re.findall(r"caac-[a-z]+-[\d_]+",earlier))
    appeared = [r for r in docs.values() if r["title"] in earlier or r["source_id"] in sources]
    families = {ho.family(r["title"]) for r in appeared}
    blocked = set(prior["excluded"]) | {k for k,r in docs.items() if
        any(r["file_sha256"]==b["file_sha256"] or r["source_id"]==b["source_id"] for b in appeared)
        or any(near(ho.family(r["title"]),a) for a in families)}
    return ids & rows.keys(), blocked, "|".join(texts)


def validate_extra(items, rows):
    check(Counter(c["mode"] for c in items) ==
          {"three":4, "range":2, "chain":2, "mixed":4, "negative":4}, "Stress count")
    for c in items:
        sources = c["sources"]
        check(len({s["doc_version_id"] for s in sources})==1, c["id"])
        for s in sources:
            raw = rows[s["unit_id"]]
            check(all(raw[k]==v for k,v in s.items() if k!="required"),c["id"])
            check(all(norm(x) in norm(raw["body_text"]) for x in s.get("required",[])), c["id"])
        text = lambda s: norm(rows[s["unit_id"]]["body_text"])
        mode = c["mode"]
        if mode=="range":
            interval = {"K05":"第十九条至第二十三条","K06":"第二百一十三条至第二百二十一条"}
            check(interval[c["id"]] in text(sources[0]),c["id"])
        elif mode=="negative":
            a,b = sources
            if c["id"] in {"K13","K14"}:
                check(norm(a["label"]) in text(b) and norm(b["label"]) not in text(a),c["id"])
            elif c["id"]=="K15":
                check("第十二条" in text(a).split("(二)")[0] and
                      "第十二条" not in text(a).split("(二)")[1].split("(三)")[0], c["id"])
            else:
                check(norm(b["label"]) in text(a) and not re.search("第[一二三四五六七八九十百]+条",text(b)[len(b["label"]):]), c["id"])
        else:
            for a,b in zip(sources,sources[1:]):
                check(norm(b["label"]) in text(a), c["id"])


def audit(cases,extra,rows):
    validate(cases,rows)
    validate_extra(extra, rows)
    manifest = load(REPORT/"prior.json")
    seen,blocked,old = history(rows,manifest)
    docs = {r["doc_version_id"]:r for r in rows.values()}
    clean_docs = sorted(set(docs)-blocked)
    copies = {ho.article(rows[u]["body_text"]) for u in seen}
    used = [s["unit_id"] for c in cases+extra for s in c["sources"]]
    all_units = {s["unit_id"] for c in cases+extra for s in cited(c)}
    check(len(used)==len(set(used)), "Reuse of a primary source across items")
    check(not seen & all_units, "Previously retrieved article")
    check(not copies & {ho.article(rows[u]["body_text"]) for u in all_units}, "Prior verbatim body copy")
    for u in all_units:
        r = rows[u]
        check(sha(r["body_text"])==r["body_sha256"] and
              clean(r["body_text"])[len(clean(r["label"])):] not in old, "Visible old body: "+u)
    qs = [c["question"] for c in cases+extra]+[c["standalone"] for c in cases if "standalone" in c]
    check(len(set(map(clean,qs)))==len(qs) and all(clean(x) not in old for x in qs),"Repeated prompt")
    reserve = load(RESERVE)
    entries = reserve["entries"]
    check(len(entries)==120 and fingerprint(reserve)==load(ARCHIVE/"freeze.json")["isolation"]["protected"],
          "Protected set changed")
    for key in ("file_sha256","doc_version_id","body_sha256","source_id","unit_id"):
        check(not {r[key] for r in entries} & {rows[u][key] for u in all_units}, "Reserve: "+key)
    check(not {r["family_sha256"] for r in entries} &
          {ho.digest(ho.family(rows[u]["title"])) for u in all_units},"Reserved title")
    tiers = {c["id"]:("address" if not c["sources"] else "family"
                      if all(s["doc_version_id"] in clean_docs for s in cited(c)) else "article")
             for c in cases+extra}
    def size(batch):
        refs = [s for c in batch for s in cited(c)]
        return dict(units=len({s["unit_id"] for s in refs}), versions=len({s["doc_version_id"] for s in refs}),
                    families=len({ho.family(s["title"]) for s in refs}),
                    sections=dict(Counter(c["sources"][0]["section"] for c in batch if c["sources"])),
                    strata=dict(Counter(tiers[c["id"]] for c in batch)))
    return dict(prior=fingerprint(manifest),files=len(manifest),historical_units=len(seen),
                historical_units_sha256=fingerprint(sorted(seen)),historical_versions=len(blocked & docs.keys()),
                protected=fingerprint(reserve),protected_families=len(entries),tiers=tiers,
                fresh_documents=clean_docs,available_in_fresh=sum(r["doc_version_id"] in clean_docs for r in rows.values()),
                primary=size(cases), stress=size(extra), all=size(cases+extra))


def build():
    cases,extra = (load(REPORT/(name+".json")) for name in ("cases","extra"))
    with closing(sg.readonly()) as conn:
        rows,_ = eligible(conn)
    check(len(rows)==EXPECTED["clauses"],"Development release changed")
    isolated = audit(cases,extra,rows)
    groups = design(cases,extra)
    folder = ROOT/"data/caac/qa-development-v1"/EXPECTED["release_id"]
    lock = dict(commits=COMMITS,runtime=RUNTIME,budget=BUDGET,order=[list(p) for p in order()],
                cases=fingerprint(cases),extra=fingerprint(extra),isolation=fingerprint(isolated),
                parts=fingerprint(groups),scripts=instrument_hashes(),rubric=sha((REPORT/"rubric.md").read_text("utf8")),
                articles=sg.SNAPSHOT,index=fingerprint(load(next(folder.glob("caac-*.json")))))
    return lock, isolated, groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare",type=str,help="Write an unused blind schedule outside the archive")
    args = parser.parse_args()
    lock,isolated,groups = build()
    if args.prepare:
        path=(ROOT/args.prepare).resolve()
        check(path.is_relative_to(ROOT/".dev") and not path.exists(),"Use a new private path")
        save_new(REPORT/"isolation.json",isolated)
        save_new(REPORT/"freeze.json",dict(lock,frozen=now()))
        save_new(path,groups)
    saved = load(REPORT/"freeze.json")
    check(isolated==load(REPORT/"isolation.json") and dict(lock,frozen=saved["frozen"])==saved,
          "Original inputs changed")
    print(fingerprint(saved),isolated["primary"],isolated["stress"],flush=True)


if __name__=="__main__":
    main()
