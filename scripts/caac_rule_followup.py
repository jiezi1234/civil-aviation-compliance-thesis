"""A second panel, after the first round of development. Preserve its first score unchanged."""
from __future__ import annotations

from contextlib import closing
import json

from caac_rule_challenge import EXTRA,EXTRA_REF,FROZEN,LOCK
from caac_rule_scan import ROOT,sg,ensure,logic,qty,ox
from caac_rule_challenge_score import count,simple

PANEL_SHA="b540e5c5eb209ee019fab0403f937992e957fecfbf8c7bd2ede17fe8dbd2159c"
LABEL_SHA="4d131942a75fa376457afbf4b02629fe326e88b76d90e725dcf730b1618db487"
RESULT=ROOT/"冻结后补充核验.json"


def followup():
    ensure(sg.file_sha(EXTRA)==PANEL_SHA and sg.file_sha(EXTRA_REF)==LABEL_SHA,"Probe changed")
    panel=json.loads(EXTRA.read_bytes())
    ensure(panel["frozen"]==FROZEN and panel["qa_reserve_sha256"]==LOCK,"Invalid manifest")
    for name,sha in FROZEN.items():
        ensure(sg.file_sha(sg.ROOT/"scripts"/name)==sha, "Recognition not frozen")
    rows={}
    with closing(sg.readonly()) as db:
        for s in panel["entries"]:
            r=sg.get_clause(db,s["unit_id"])
            ensure(all(r[k]==s[k] for k in ("body_sha256","file_sha256","source_id","doc_version_id")),"Wrong source")
            text=r["body_text"]
            numeric,h=qty.discover(text)
            signals=logic.signals(text,list(ox.lists(text)))
            rows[s["id"]]=dict(doc=r["title"],label=r["label"],source=s["unit_id"],quantities=numeric,held=h,
                               signals=signals,body=text)
    # Only score after all predictions have been generated.
    ref=json.loads(EXTRA_REF.read_bytes())
    ensure(ref["sample"]==PANEL_SHA and set(ref["entries"])==set(rows),"Unpaired rows")
    for k,x in rows.items():
        t=x.pop("body")
        r=ref["entries"][k]
        ensure(all(t.count(q["text"])==1 for q in r["quantities"]) and
               (not r["signal"] or t.count(r["signal"][1])==1),"Reference not unique")
        x["score"]=count(r,x)
        obs=[simple(q) for q in x["quantities"]]
        x["missing"]=[q for q in r["quantities"] if q not in obs]
        x["extra"]=[q for q in obs if q not in r["quantities"]]
    summary={k:sum(x["score"][k] for x in rows.values()) for k in next(iter(rows.values()))["score"]}
    return dict(panel=PANEL_SHA,labels=LABEL_SHA,frozen=FROZEN,rows=rows,summary=summary,
                purpose="one_probe_assistant_prelabel_not_external_adjudication",approved=0)


if __name__=="__main__":
    first=followup()
    if RESULT.exists():
        ensure(first==json.loads(RESULT.read_bytes()),"Frozen results cannot be overwritten")
    else:
        sg.save(RESULT,first)
    print(sg.file_sha(RESULT),sg.pack(first["summary"]))
