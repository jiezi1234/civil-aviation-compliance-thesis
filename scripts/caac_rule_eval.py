"""Evaluate the graph only after extraction. Emit complete review evidence, no business approvals."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from itertools import product
from operator import gt,ge,lt,le,eq

import caac_rule_graph as g
import caac_rule_policy as policy
import caac_rule_probe as neo
from caac_rule_graph import sg,gate,logic,qty,pack,read,ensure,fingerprint

RESULT=g.ROOT/"核验结果.json"
QUEUE=g.ROOT/"规则核对单.json"
RISK=sg.OUT/"语义复核线索.json"
NOTES_SHA="5bb04c36e05186d152e568365f5daa9192f63dc954198c0db47632e070f7e6b9"
LABEL_SHA="bae3773cf32bd57f95e8944a295e226905f6a32593f1b8dbe5f19a3e94c351c7"
TRI=(True,False,None)
COMPARATORS={"gte":ge,"lte":le,"gt":gt,"lt":lt,"eq":eq}


def table(tree):
    """Exhaustive for short flat groups. Missing inputs use None, never coerced to false."""
    leaves=list(logic.leaves(tree))
    ensure(len(leaves)<=8 and tree["op"] in ("all","any") and len(tree["args"])==len(leaves),
           "Do not extrapolate this check to larger or nested trees")
    stats=Counter()
    for v in product(TRI,repeat=len(leaves)):
        facts={k["key"]:x for k,x in zip(leaves,v,strict=True)}
        decision=logic.truth(tree,facts)
        # An unknown means that the two extreme completions yield different monotone results.
        judge=all if tree["op"]=="all" else any
        low=judge(x is True for x in v)
        high=judge(x is not False for x in v)
        ensure(decision is (low if low==high else None),"three_valued_error")
        stats["unknown" if decision is None else "true" if decision else "false"]+=1
    return dict(stats)


def exception_trials(x):
    trials=[]
    for cond,exclude in product(TRI,repeat=2):
        facts={x["exception"]["key"]:exclude}
        target=logic.target_applicability(x,x["target"]["key"],cond,facts)
        peer=logic.target_applicability(x,x["peer"]["key"],cond,facts)
        expect=False if cond is False or exclude is True else True if cond is True and exclude is False else None
        ensure(target is expect and peer is cond, "exception_leak")
        trials.append(dict(trigger=cond,excluded=exclude,target=target,peer=peer))
    return trials


def boundaries(q):
    limits=q["limits"]
    if not limits or "anchor_missing" in q["issues"] or any(x["op"] not in COMPARATORS for x in limits):
        return dict(status="do_not_compare",trials=[])
    unit=limits[0]["unit"]
    trials=[]
    for bound in limits:
        n=Decimal(bound["value"])
        for direction in (-1,0,1):
            sample=n+Decimal(direction)
            if sample<0:
                continue
            r=qty.compare(q,qty.decimal_string(sample),unit,period=q["period"],anchor=q["anchor"])
            expect=all(COMPARATORS[x["op"]](sample,Decimal(x["value"])) for x in limits)
            ensure(r is expect, "bad_boundary")
            trials.append(dict(value=qty.decimal_string(sample),unit=unit,met=r))
    return dict(status="arithmetic_only",trials=trials)


def protected_checks(api):
    f=gate.cp.pilot.direct.v.LABELS
    ensure(sg.file_sha(f)==LABEL_SHA,"Different development references")
    counts=Counter()
    for x in read(f)["samples"]:
        for a in x["reference"]:
            for field in g.ox.FIELDS:
                reply=api.answer(x["unit_id"],a["kind"],a["focus"],field,on="2026-12-17",case={})
                ensure(reply["status"]=="source_only" and reply["values"] is None and
                       set(reply)=={"status","reason","values","citation"} and
                       reply["citation"]["body_sha256"]==x["body_sha256"] and
                       reply["citation"]["unit_id"]==x["unit_id"], "unreviewed_rule_exposed")
                counts[reply["reason"]]+=1
    return dict(checks=sum(counts.values()),reasons=dict(counts),released=0)


def queue(data):
    waiting={}
    for k in sorted(data["rules"]):
        b=policy.bundle(data,k)
        sha=fingerprint(b)
        if sha in waiting:
            continue
        waiting[sha]=dict(pending=policy.template(b),roles=sorted(policy.DECISIONS),
                          blocks=sorted({v for r in b["rules"] for v in r["blocks"]}))
    ensure(sum(len(x["pending"]["keys"]) for x in waiting.values())==len(data["rules"]), "review_unit_mismatch")
    return dict(units=waiting,graph=fingerprint(data),status="pending",approved=0)


def audit(data,protected):
    ensure(sg.file_sha(RISK)==NOTES_SHA, "Different Q review")
    notes=read(RISK)
    old={v["id"]:v for r in notes["rows"] for v in r["checks"]}
    ensure(set(data["rules"])==set(old) and all(data["rules"][k]["upstream_sha256"]==v["claim_sha"]
            for k,v in old.items()),"Upstream changed")
    original=read(neo.RESULT)
    expected=neo.metrics(data,neo.expected(data))
    ensure(original==dict(expected,remaining_nodes=0,rolled_back=True),"Neo4j did not return the expected graph")
    tables={k:table(x["expr"]) for k,x in data["groups"].items()}
    local={k:exception_trials(x) for k,x in data["exceptions"].items() if x["axis"]=="recipients"}
    checks={k:boundaries(x) for k,x in data["quantities"].items()}
    full={k for k,x in old.items() if x["complete"]}
    holding={k for k,r in data["rules"].items() if r["blocks"]}
    previous={k for k in full if old[k]["risks"]}
    before=dict(matched=len(full),flagged=len(previous),now_flagged=len(full&holding),
                previously_flagged_still_held=len(previous&holding),missed_then_held=sorted((full&holding)-previous))
    info=dict(graph=g.summary(data),prior_full_matches=before,protected=protected,
              logic_trials=sum(sum(t.values()) for t in tables.values()),
              exception_trials=sum(len(x) for x in local.values()),boundary_trials=sum(len(v["trials"]) for v in checks.values()),
              non_computable=sum(not v["trials"] for v in checks.values()),neo_walks=expected["walks"],
              review_units=len(queue(data)["units"]),published=0)
    return dict(graph_sha256=fingerprint(data),summary=info,tables=tables,local=local,numeric=checks,
                previous={k:dict(full=v["complete"],risks=v["risks"]) for k,v in old.items()},
                remark="development diagnostics only")


def run():
    api=policy.Protected()
    data=read(g.GRAPH)
    ensure(fingerprint(data)==api._seal,"Changed during checks")
    report=audit(data,protected_checks(api))
    sg.save(RESULT,report)
    sg.save(QUEUE,queue(data))
    return report


if __name__=="__main__":
    data=run()
    print(pack({k:v for k,v in data["summary"].items() if k!="graph"}))
