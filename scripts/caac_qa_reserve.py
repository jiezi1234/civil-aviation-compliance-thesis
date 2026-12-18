"""Reserve disjoint document families for future QA authoring. No model output or labels read."""
from collections import Counter
from difflib import SequenceMatcher
import json

import caac_fourth_panel as panel
import caac_qa_paths as paths
import caac_source_graph as sg
from caac_source_graph import ensure

h = panel.h
MANIFEST = panel.PANEL.parent / "34-独立评测预留清单.json"
SEED = "caac-qa-reserve-20261217-v1"
PLAN = {
    "FLFG": (0, 0, 1, 0),
    "MHGZ": (3, 14, 8, 4),
    "GFXWJ": (7, 58, 19, 6),
}
LENGTHS = ("lt30", "30to205", "206to700", "gt700")


def band(text):
    n = len(text)
    return 0 if n<30 else 1 if n<=205 else 2 if n<=700 else 3


def near(a, b):
    if a in b or b in a:
        return True
    s = SequenceMatcher(None, a, b, autojunk=False)
    return s.real_quick_ratio()>=.82 and s.quick_ratio()>=.82 and s.ratio()>=.82


def population():
    rows, _, sources, _, by_uid, texts, _, audit = panel.population()
    q = json.loads(panel.PANEL.read_bytes())["samples"]
    seen = [v for r in q for v in r["job"]["targets"]+r["job"]["context_only"]]
    examples = {key for key,_ in paths.VERSIONS.values()}
    touched = audit | examples | {v["unit_id"] for v in seen}
    sources.update(by_uid[u]["source_id"] for u in touched if u in by_uid)
    texts = {t for t in texts if t} | {h.article(by_uid[u]["body_text"]) for u in touched if u in by_uid}
    blocked = [r for r in rows if r["source_id"] in sources]
    banned_files = {r["file_sha256"] for r in blocked}
    banned_names = {h.family(r["title"]) for r in blocked}
    copies = {h.article(r["body_text"]) for r in blocked}
    names = {r["title"] for r in rows if r["source_id"] not in sources}
    allowed = {title for title in names if not any(near(h.family(title), x) for x in banned_names)}
    pool = [r for r in rows if r["source_id"] not in sources and r["file_sha256"] not in banned_files
            and r["title"] in allowed and h.article(r["body_text"]) not in copies]
    return pool, sorted(t for t in texts if t), sources


def select():
    ensure(sg.file_sha(sg.ART / "条文集.jsonl")==sg.SNAPSHOT, "Changed corpus")
    pool, known, blocked = population()
    result, families, passages, files, ids, missing = [], [], [], set(), set(), []
    for section in PLAN:
        for size in (3,0,2,1):
            want = PLAN[section][size]
            if not want:
                continue
            choices = [r for r in pool if r["section"]==section and band(r["body_text"])==size]
            for r in sorted(choices,key=lambda x:h.digest(SEED+x["unit_id"])):
                name, t = h.family(r["title"]), h.article(r["body_text"])
                if not name or len(t)<8 or r["file_sha256"] in files or r["source_id"] in ids:
                    continue
                if any(near(name,n) or near(n,name) for n in families):
                    continue
                if any(near(t,v) or near(v,t) for v in known+passages):
                    continue
                result.append(dict(id=f"R{len(result)+1:03d}", unit_id=r["unit_id"], section=section,
                                   source_id=r["source_id"], doc_version_id=r["doc_version_id"],
                                   file_sha256=r["file_sha256"], body_sha256=r["body_sha256"],
                                   family_sha256=h.digest(name), length_band=LENGTHS[size],
                                   status="reserved_unlabeled"))
                families.append(name)
                passages.append(t)
                files.add(r["file_sha256"])
                ids.add(r["source_id"])
                want -= 1
                if not want:
                    break
            if want:
                missing.append([section,LENGTHS[size],want])
    ensure(len(ids)==len(result)==len(files) and not blocked & ids, "Family leakage")
    return dict(seed=SEED, snapshot=sg.SNAPSHOT, excluded_sources=len(blocked),
                eligible_before_pair_filter=len(pool), target=len(result)+sum(x[2] for x in missing),
                selected=len(result), shortfall=missing, groups=dict(Counter(r["section"] for r in result)),
                length_bands=dict(Counter(r["length_band"] for r in result)),
                questions=0, approved=0, entries=result)


if __name__=="__main__":
    selected = select()
    h.save(MANIFEST, selected)
    print(sg.pack({k:v for k,v in selected.items() if k!="entries"}))
