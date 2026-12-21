"""Second, offline check of partial coverage inside a fragment with an existing action.

These probes only prioritize human inspection. They cannot rewrite an action, assign
a role, give an approval or send a request. The original coverage stays byte-identical.
"""
import argparse
from collections import Counter
from pathlib import Path
import re
import json

import caac_clause_current as current
from caac_clause_coverage import check
from caac_whole_tasks import sg,ctx,ensure

# Four ideographs permit two two-character units. This is a review heuristic only.
LONG=4
HAN=re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0002FA1F]")
WORD=re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0002FA1F]+")
ROLE_KEYS=("actors","recipients","conditions","exceptions","materials","times")
ALERTS={"conflict","pending"}


def opening(t,start,right,peers):
    """First run of unassigned characters; a role or action blocks continuation."""
    closed=[p["focus"] for p in peers]
    closed.extend(r for p in peers for k in ROLE_KEYS for r in p[k])
    if any(a<=start<b for a,b,_ in closed):
        return None
    stop=min([right]+[a for a,b,_ in closed if start<a<right])
    run=WORD.match(t,start,stop)
    if run and len(run[0])>=2:
        return sg.span(t,start,run.end(),run[0])
    return None


def remainder(t,piece,event,peers):
    """A predicate immediately followed by a bounded recipient may govern a second action.
    Stop at the next role, action, delimiter or leaf end. Never label the residual text as a verb.
    """
    left,right,_=piece
    head=event["focus"]
    for who in event["recipients"]:
        if not (left<=head[0]<head[1]==who[0]<who[1]<right):
            continue
        text=opening(t,who[1],right,peers)
        if text:
            yield ("recipient_tail",text,who)


def probe(d,*,threshold=LONG):
    """Accept only a traceable draft from the earlier pipeline. No reference labels are read."""
    ensure(type(threshold) is int and 2<=threshold<=12,"Bad review threshold")
    ensure(d["issued"]==0 and d["authority"]=="draft_only","Only inspect an unreleased result")
    case=d["case"]
    t=current.inputs.schema.source_text({"T":case["source"]})
    cov=d["coverage"]
    check(t,d,case,cov,list(d["readings"]))
    ensure(d["tree"]==current.inputs.tree.build(t),"Structural index changed")
    ensure(Counter(q["state"]for q in cov["forward"])==Counter(cov["counts"]),
           "Fragment state counts changed")
    ensure(Counter(q["disposition"]for q in cov["decisions"])==Counter(cov["decision_counts"]),
           "Decision counts changed")
    cards={a["id"]:a for a in case["cards"]}
    queue=[]
    for q,leaf in zip(cov["forward"],d["tree"]["leaves"]):
        ensure(q["node"]==leaf["node"] and q["i"]==leaf["i"] and q["state"] in current.coverage.STATES,
               "Piece or status changed")
        if q["state"] not in ALERTS:
            expected="action" if q["actions"] else "linked" if q["linked"] else "explained"
            ensure(not q["limitations"] and q["state"]==expected,"Unresolved fragment marked clear")
        peers=[cards[k]["event"] for k in q["actions"]]
        for key in q["actions"]:
            card=cards[key]
            e=card["event"]
            focus=e["focus"]
            problems=[]
            if len(HAN.findall(focus[2]))>=threshold:
                problems.append(("long_focus",focus,None))
            prior=card["proposed"]
            if prior[0]==focus[0] and focus[1]<prior[1]<=q["span"][1]:
                detached=opening(t,focus[1],prior[1],peers)
                if detached:
                    problems.append(("shortened_focus",detached,None))
            problems.extend(remainder(t,q["span"],e,peers))
            for code,span,role in problems:
                ensure(q["span"][0]<=span[0]<span[1]<=q["span"][1],"Outside the current fragment")
                queue.append(dict(i=q["i"],node=q["node"],card=key,claim_sha=card["claim_sha"],
                                  head=focus,code=code,evidence=span,recipient=role,
                                  already_flagged=q["state"] in ALERTS))
    return dict(sample_id=d["sample_id"],unit_id=case["source"]["unit_id"],
                body_sha256=sg.digest(t),file_sha256=case["source"]["file_sha256"],
                review_only=True,threshold=threshold,issued=0,requests=0,
                alerts=queue,counts=dict(Counter(k["code"]for k in queue)),
                extra_pieces=sorted({a["i"]for a in queue if not a["already_flagged"]}))


def infer(c,sid,whole,blind=None,local=None):
    d=current.infer(c,sid,whole,blind,local)
    return dict(**d,partial_check=probe(d))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input",required=True,type=Path,help="Saved output of caac_clause_current or caac_clause_pipeline")
    ap.add_argument("--output",type=Path,help="Write a new review queue without modifying the input")
    args=ap.parse_args()
    schema=current.inputs.schema.inspect
    data=json.loads(args.input.read_text("utf-8-sig"),object_pairs_hook=schema.unique,parse_constant=schema.forbid)
    result=probe(data)
    if args.output:
        ensure(args.output.resolve()!=args.input.resolve(),"Choose a separate output")
        ctx.freeze(args.output,result)
        print("checks",len(result["alerts"]),"issued",result["issued"])
    else:
        print(sg.pack(result))


if __name__=="__main__":
    main()
