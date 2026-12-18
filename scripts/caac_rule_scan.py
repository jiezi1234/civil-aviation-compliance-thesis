"""Blind-to-reference raw recognition for the fixed development panel. No authority inference."""
from __future__ import annotations

from contextlib import closing
import json

import caac_open_extract as ox
import caac_rule_logic as logic
import caac_rule_quantity as qty
from caac_rule_challenge import PANEL, LOCK
import caac_source_graph as sg
from caac_source_graph import ensure

ROOT=sg.DATA/"rule-semantics-v1"
FIRST=ROOT/"跨文件首次识别.json"
CURRENT=ROOT/"跨文件当前识别.json"
SAMPLE_SHA="0120d97a24ec0793c0858283f61a3d72bf02c76bc3a629a086fd69ea0a341052"


def scan():
    ensure(sg.file_sha(PANEL)==SAMPLE_SHA,"Sample drift")
    payload=json.loads(PANEL.read_bytes())
    ensure(payload["qa_reserve_sha256"]==LOCK,"Reserve drift")
    output={}
    with closing(sg.readonly()) as db:
        for entry in payload["entries"]:
            row=sg.get_clause(db,entry["unit_id"])
            ensure(all(entry[k]==row[k] for k in ("body_sha256","file_sha256","source_id","doc_version_id")),
                   "Sample does not identify a unique original")
            text=row["body_text"]
            signals=logic.signals(text,list(ox.lists(text)))
            values,held=qty.discover(text)
            output[entry["id"]]=dict(signals=signals,quantities=values,held=held)
    return dict(sample=SAMPLE_SHA,inputs={name:sg.file_sha(sg.ROOT/"scripts"/name) for name in (
                "caac_rule_scan.py","caac_rule_quantity.py","caac_rule_logic.py","caac_open_extract.py")},outputs=output)


if __name__=="__main__":
    result=scan()
    if not FIRST.exists():
        sg.save(FIRST,result)
    sg.save(CURRENT,result)
    print("first",sg.file_sha(FIRST),"current",sg.file_sha(CURRENT))
