"""Render one portable paired review using the first-round page typography and controls."""
from pathlib import Path
from urllib.parse import urlsplit

from .judge import base_key
from .paired_protocol import COMMITS
from .protocol import check, pack

BASE = Path(__file__).parent


def short_turn(turn,r,note):
    perf=turn["runtime"].get("inference",{})
    return dict(answer=turn["answer"],correct=r["correct"],status=turn["status"],
                note=note["note"],tag=note["tag"],symptom=r["symptom"],reason=turn["decision"]["reason"],
                action=turn["action"],need=r["need"],missing=r["missing"],read=r["read"],
                candidate=bool(turn.get("candidate_only")) or r["action"]=="error",
                calls=len(perf.get("chat_stages",[])),failures=perf.get("failed",0),
                ms=round(turn["ms"]),ranks={k:d["ranks"] for k,d in r["ranks"].items() if d},
                tools=[dict(name=t["tool"],ms=t.get("elapsed_ms"),status=t["status"])
                       for t in turn["runtime"].get("tools",[])],
                cites=[dict(ref=c["ref"],uid=c["unit_id"],start=c["start"],end=c["end"],
                            exact=v,related=b)
                       for c,v,b in zip(turn["citations"],r["verified"],r["support"],strict=True)],
                steps=[[dict(src=s["src"],dst=s["dst"],scope=s["qualifier"],quote=s["spans"][0][3])
                        for s in p] for p in turn["paths"]])


def bundle(cases, groups, rows, runs, scores, reviews, stats, layers, structure):
    tips={}
    tasks={t["key"]:t["messages"] for part in groups.values() for t in part}
    for k in tasks:
        orig=base_key(k)
        c=cases[orig]
        ref=c["sources"]
        item=dict(key=k,group=k[0],messages=tasks[k],reference=c["reference"],stratum=layers[orig],
                  sources=[s["unit_id"] for s in ref],required=[x for s in ref for x in s.get("required",[])],
                  detail=c.get("distinction","") if k[0]=="C" else "",
                  other=c.get("alternative",{}).get("unit_id") if k[0]=="C" else None,
                  mode=c.get("mode"),related=[])
        item["related"]=[z for z in (orig,"S"+orig[1:] if orig[0]=="C" else "","R"+orig)
                         if z and z!=k and z in tasks]
        for a in COMMITS:
            block=[short_turn(t,r,v) for t,r,v in zip(runs[a][k],scores[a][k],reviews[a][k],strict=True)]
            item[a]=dict(correct=all(t["correct"] for t in block),turns=block,
                         issues=list(dict.fromkeys(t["symptom"] for t in block if not t["correct"])),
                         links=structure[a].get(k,{}).get("edges"))
        tips[k]=item
    texts={}
    for uid,r in rows.items():
        url=urlsplit(r["url"])
        check(url.scheme in {"http","https"} and url.netloc and not url.username,"Unexpected source URL")
        texts[uid]={k:r[k] for k in ["title","label","body_text","page_start","page_end","url","doc_version_id"]}
    return dict(items=tips,articles=texts,summary=stats["paired"]["compare"],
                arms={k:{x:v[x] for x in ("main_turns","retrieval","clarify")} for k,v in stats["metrics"].items()})


def render(*args):
    payload=pack(bundle(*args)).replace("<",r"\u003c").replace("&",r"\u0026")
    css=(BASE/"review.html").read_text("utf8").split("<style>",1)[1].split("</style>",1)[0]
    page=(BASE/"paired_review.html").read_text("utf8")
    return page.replace("__BASE_STYLE__",css).replace("__RECORDS__",payload)
