"""Final transfer check. Weaker and longer material remains after the modal-rich selection."""
import re
import caac_whole_panel as panel
import caac_whole_validation_panel as vp
from caac_whole_validation import ctx, sg, ensure, PANEL_SHA

DEST = ctx.DOC / "40-迁移检查清单.json"
SEED = "caac-whole-transfer-v1-20261218"
GOAL = 6
CUE = r"应|须|不得|可以|负责|开展|执行|管理|处理|接受|采取|组织|遵守|报告|协调|实施|检查"


def sample():
    reserve = panel.reserve
    ensure(sg.file_sha(sg.ART/"条文集.jsonl") == sg.SNAPSHOT and sg.file_sha(panel.PANEL)==ctx.U_SHA and
           sg.file_sha(vp.V)==PANEL_SHA, "Prior samples changed")
    protected = panel.excluded() + ctx.read(panel.PANEL)["entries"] + ctx.read(vp.V)["entries"]
    pool, known, _ = reserve.population()
    blocked = {x["source_id"] for x in protected}
    files = {x["file_sha256"] for x in protected}
    family, article = reserve.h.family, reserve.h.article
    banned = [r for r in pool if r["source_id"] in blocked]
    names = {family(x["title"]) for x in banned}
    copies = {article(x["body_text"]) for x in banned} | set(known)
    ensure(len(names) == len(protected), "Exclusion incomplete")
    selected = []
    for r in sorted(pool, key=lambda x: (0 if re.search(vp.FILTER,x["body_text"]) else 1 if
                    re.search("应|须|不得|可以",x["body_text"]) else 2, sg.digest(SEED+x["unit_id"]))):
        if r["source_id"] in blocked or r["file_sha256"] in files:
            continue
        text = r["body_text"]
        if not 30 <= len(text) <= 860 or not re.search(CUE, text):
            continue
        title, normalized = family(r["title"]), article(text)
        if not title or len(normalized) < 20 or any(reserve.near(title, n) for n in names):
            continue
        if any(reserve.near(normalized, n) for n in copies if n):
            continue
        selected.append(dict(id=f"W{len(selected)+1:02d}", family=sg.digest(title), length=len(text),
                             **{k:r[k] for k in ("unit_id","file_sha256","source_id","doc_version_id","body_sha256")}))
        names.add(title)
        blocked.add(r["source_id"])
        files.add(r["file_sha256"])
        copies.add(normalized)
        if len(selected) == GOAL:
            break
    return dict(seed=SEED, desired=GOAL, entries=selected, protected=len(protected),
                status="development_transfer_no_reuse", sample_cue=CUE)


if __name__=="__main__":
    dataset = sample()
    ctx.freeze(DEST,dataset)
    print(sg.file_sha(DEST),[x["length"] for x in dataset["entries"]])
