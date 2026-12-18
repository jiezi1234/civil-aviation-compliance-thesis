"""Select additional validation material using metadata and structural cues only."""
import json
import re
from collections import Counter

import caac_whole_panel as panel
from caac_whole_context import sg, ensure, DOC, U_SHA, freeze

V = DOC / "39-后续文件隔离验证清单.json"
SEED = "whole-rules-isolated-V-v1-20261218"
N = 10
LENGTH = (30, 360)
FILTER = r"不得|禁止|应当|应由|必须|可以|有权|负责|应[在于按当向]"


def select():
    ensure(sg.file_sha(panel.PANEL) == U_SHA and sg.file_sha(sg.ART/"条文集.jsonl") == sg.SNAPSHOT,
           "Frozen population changed")
    protected = panel.excluded() + json.loads(panel.PANEL.read_bytes())["entries"]
    reserve = panel.reserve
    pool, known, _ = reserve.population()
    blocked = {x["source_id"] for x in protected}
    files = {x["file_sha256"] for x in protected}
    family, article = reserve.h.family, reserve.h.article
    banned = [r for r in pool if r["source_id"] in blocked]
    names = {family(x["title"]) for x in banned}
    copies = {article(x["body_text"]) for x in banned} | set(known)
    ensure(len(names) == len(protected), "Prior exclusions incomplete")
    log = Counter()
    selected = []
    for row in sorted(pool, key=lambda r: sg.digest(SEED + r["unit_id"])):
        if row["source_id"] in blocked or row["file_sha256"] in files:
            continue
        t = row["body_text"]
        if not LENGTH[0] <= len(t) <= LENGTH[1] or not re.search(FILTER, t):
            continue
        title, text = family(row["title"]), article(t)
        if not title or len(text) < 20 or any(reserve.near(title, n) for n in names):
            log["near_title_or_short"] += 1
            continue
        if any(reserve.near(text, v) for v in copies if v):
            log["near_body"] += 1
            continue
        selected.append(dict(id=f"V{len(selected)+1:02d}", family=sg.digest(title),
                             **{k: row[k] for k in ("source_id", "unit_id", "file_sha256", "doc_version_id", "body_sha256")}))
        files.add(row["file_sha256"])
        blocked.add(row["source_id"])
        names.add(title)
        copies.add(text)
        if len(selected) == N:
            break
    return dict(entries=selected, seed=SEED, prior=len(protected), desired=N, lengths=list(LENGTH),
                status="separate_documents_development_only", rejected_before_stop=dict(log))


if __name__ == "__main__":
    chosen = select()
    freeze(V, chosen)
    print(sg.file_sha(V), len(chosen["entries"]), chosen["rejected_before_stop"])
