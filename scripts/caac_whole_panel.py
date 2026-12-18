"""Choose additional documents without reusing any QA, S or T document family."""
import json
import re
from collections import Counter

import caac_qa_reserve as reserve
import caac_rule_challenge as prior
import caac_source_graph as sg
from caac_source_graph import ensure
from caac_rule_scan import SAMPLE_SHA
from caac_rule_followup import PANEL_SHA

DOC=prior.DOC
ROOT=sg.DATA/"whole-rules-v1"
PANEL=DOC/"38-新增文件与抽样记录.json"
SEED="whole-rule-38-v1-20261218"
PLAN=[
    ("reference",3,r"本(?:规定|规则|办法|文|条例|细则|法|章)第|前条|前款|上一条|前项|本条第"),
    ("coreference",3,r"其[^\s，。；]{1,12}|上述|该[^\s，。；]{1,12}|前述|以下简称"),
    ("plain",2,r"应当|必须|不得|可以"),
]


def excluded():
    protected=[]
    for path,sha in ((reserve.MANIFEST,prior.LOCK),(prior.PANEL,SAMPLE_SHA),(prior.EXTRA,PANEL_SHA)):
        ensure(sg.file_sha(path)==sha,"Reference set changed")
        protected.extend(json.loads(path.read_bytes())["entries"])
    ensure(len(protected)==151,"Incomplete prior exclusion")
    return protected


def sample():
    ensure(sg.file_sha(sg.ART/"条文集.jsonl")==sg.SNAPSHOT,"Changed corpus")
    pool,known,_=reserve.population()
    protected=excluded()
    files={x["file_sha256"] for x in protected}
    skip={x["source_id"] for x in protected}
    banned=[r for r in pool if r["source_id"] in skip]
    family,article=reserve.h.family,reserve.h.article
    names={family(x["title"]) for x in banned}
    copies={article(x["body_text"]) for x in banned}
    ensure(len(names)==151,"Protected families omitted")
    keep={t for t in {r["title"] for r in pool} if not any(reserve.near(family(t),n) for n in names)}
    out=[]
    for name,want,pattern in PLAN:
        choices=[r for r in pool if r["title"] in keep and r["file_sha256"] not in files and
                 32<=len(r["body_text"])<=245 and re.search(pattern,r["body_text"]) and
                 re.search(r"不得|禁止|应当|应由|必须|可以|有权|负责|应[在于按当向]",r["body_text"])]
        for row in sorted(choices,key=lambda r:sg.digest(SEED+r["unit_id"])):
            n,t=family(row["title"]),article(row["body_text"])
            if not n or len(t)<20 or row["source_id"] in skip or row["file_sha256"] in files:
                continue
            if any(reserve.near(n,v) or reserve.near(v,n) for v in names):
                continue
            if any(reserve.near(t,x) or reserve.near(x,t) for x in copies if x) or any(
                    reserve.near(t,x) or reserve.near(x,t) for x in known if x):
                continue
            out.append(dict(id=f"U{len(out)+1:02d}",topic=name,family=sg.digest(n),
                            **{k:row[k] for k in ("unit_id","source_id","file_sha256","body_sha256","doc_version_id")}))
            names.add(n)
            files.add(row["file_sha256"])
            skip.add(row["source_id"])
            copies.add(t)
            want-=1
            if not want:
                break
    return dict(entries=out,seed=SEED,excluded_prereserved=len(protected),section_counts=dict(Counter(r["topic"] for r in out)),
                desired={k:n for k,n,_ in PLAN},snapshot=sg.SNAPSHOT,status="development_probe_not_final_qa")


if __name__=="__main__":
    plan=sample()
    if PANEL.exists():
        ensure(json.loads(PANEL.read_bytes())==plan,"Sample drift")
    else:
        sg.save(PANEL,plan)
    print(sg.file_sha(PANEL),plan["section_counts"])
