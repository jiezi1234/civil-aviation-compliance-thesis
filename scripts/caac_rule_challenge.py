"""Reserve a *development* challenge by document family before testing the compiler."""
from __future__ import annotations

from collections import Counter
import json
import re

import caac_qa_reserve as reserve
import caac_source_graph as sg
from caac_source_graph import ensure

DOC = reserve.MANIFEST.parent
PANEL = DOC / "37-跨文件语义开发样本.json"
REFERENCE = DOC / "37-跨文件语义核对基准.json"
EXTRA = DOC / "37-冻结后补充抽样.json"
EXTRA_REF = DOC / "37-补充样本复核基准.json"
FROZEN = {
    "caac_rule_logic.py":"d446e7c933a4da064b7b8639f83c283c325b10ce3865125a03fdd6efb064bfe1",
    "caac_rule_quantity.py":"a7593c44de076a294c40022c06c0100d961cb34612ae32e051d559e7d50d7468",
}
LOCK = "027e598f273b5b3758a5f6d7ce5a0b4c2630661aea3a75821fe962ede7abddfc"
SEED = "caac-rule-dev-37-a"
PLAN = (
    ("exception",2,r"除外"),
    ("enumeration",3,r"同时具备|同时符合|下列情形之一|下列情况之一"),
    ("quantity",6,r"至少|不低于|不得低于|不得超过|不超过|不少于|少于|大于"),
    ("time",5,r"每.+?次|小时内|日内|年内"),
    ("coordination",5,r"或者"),
)


def sample(*,extra=False):
    ensure(sg.file_sha(reserve.MANIFEST)==LOCK and sg.file_sha(sg.ART/"条文集.jsonl")==sg.SNAPSHOT,
           "Different study data")
    pool,prior,_=reserve.population()
    reserved=json.loads(reserve.MANIFEST.read_bytes())["entries"]
    protected={r["source_id"] for r in reserved}
    files={r["file_sha256"] for r in reserved}
    family=reserve.h.family
    article=reserve.h.article
    families={family(x["title"]) for x in pool if x["source_id"] in protected}
    ensure(len(families)==len(reserved)==120,"Invalid reserve")
    plan,seed,prefix=PLAN,SEED,"S"
    if extra:
        for name,sha in FROZEN.items():
            ensure(sg.file_sha(sg.ROOT/"scripts"/name)==sha, "Recognition not frozen")
        ensure(sg.file_sha(PANEL)=="0120d97a24ec0793c0858283f61a3d72bf02c76bc3a629a086fd69ea0a341052",
               "Different development sample")
        for x in json.loads(PANEL.read_bytes())["entries"]:
            protected.add(x["source_id"])
            files.add(x["file_sha256"])
        families.update(family(x["title"]) for x in pool if x["source_id"] in protected)
        seed,prefix="caac-rule-probe-37-b","T"
        plan=(("quantity",6,PLAN[2][-1]),("time",4,PLAN[3][-1]),("coordination",2,PLAN[4][-1]))
    copies={article(x["body_text"]) for x in pool if x["source_id"] in protected}
    permitted={t for t in {x["title"] for x in pool} if not any(reserve.near(family(t),v) for v in families)}
    entries=[]
    for topic,count,regex in plan:
        rows=[x for x in pool if x["title"] in permitted and 25<=len(x["body_text"])<=240
              and re.search(regex,x["body_text"])]
        for x in sorted(rows,key=lambda y:sg.digest(seed+y["unit_id"])):
            if x["source_id"] in protected or x["file_sha256"] in files:
                continue
            name=family(x["title"])
            if any(reserve.near(name,t) for t in families):
                continue
            passage=article(x["body_text"])
            if len(passage)<18 or any(reserve.near(passage,t) for t in copies) or \
                    any(reserve.near(passage,t) for t in prior if t):
                continue
            entries.append(dict(id=f"{prefix}{len(entries)+1:02d}",topic=topic,family=sg.digest(name),
                                **{k:x[k] for k in ("unit_id","body_sha256","source_id","file_sha256","doc_version_id")}))
            protected.add(x["source_id"])
            families.add(name)
            files.add(x["file_sha256"])
            copies.add(passage)
            count-=1
            if not count:
                break
    result=dict(seed=seed,snapshot=sg.SNAPSHOT,qa_reserve_sha256=LOCK,status="development_only",
                desired=dict((a,b) for a,b,_ in plan),observed=dict(Counter(e["topic"] for e in entries)),entries=entries)
    if extra:
        result["frozen"]=FROZEN
    return result


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--extra",action="store_true")
    option=parser.parse_args().extra
    path=EXTRA if option else PANEL
    data=sample(extra=option)
    if path.exists():
        ensure(data==json.loads(path.read_bytes()),"Do not replace a locked sample")
    else:
        sg.save(path,data)
    print(sg.file_sha(path),data["observed"])
