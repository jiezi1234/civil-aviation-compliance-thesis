"""Score the sealed panel by offline replay. No model calls or adjustment of reference spans."""
import asyncio
from collections import Counter
from copy import deepcopy
import json

import caac_third_run as run
import caac_role_recheck as recheck
import caac_scope_eval as audit
import caac_validation_eval as score
import caac_shared_scope as scope

v,p,require=run.v,run.p,run.h.require
STAGES=("initial","roles","recheck","events","scope","admitted")


def pipeline(plan,base,records):
    # Run the frozen extractors only where the role model produced a valid response.
    ok={x["sample_id"]:x for x in records if x["state"]=="success" and not x["issues"]}
    subset=[(job,sid) for job,sid in plan if sid in ok]
    chosen=[f for f in base["facts"] if f["sample_id"] in ok]
    aids={scope.aid(f) for f in chosen if f.get("action")}
    raw=dict(base,facts=chosen,groups={k:g for k,g in base["groups"].items() if set(g["members"])<=aids})
    valid=[ok[s] for j,s in subset]
    prev=run.prior.roles.build(subset,raw,valid)
    reviewed=recheck.build(subset,raw,valid)
    events=scope.prev.normalize(subset,reviewed)
    current=scope.normalize(subset,events)
    preview=scope.preview(subset,current)
    bypass=[sid for j,sid in plan if sid not in ok]
    # Missing actions still count against the same reference. Do not infer roles
    # from a missing role response, or promote an unreviewed action to the graph.
    for f in base["facts"]:
        if f["sample_id"] not in bypass:
            continue
        copy=deepcopy(f)
        if f["fact"]["kind"] in ("要求","后果"):
            for field in score.score.ROLES:
                copy["fact"][field]=[]
            copy["status"]="hold"
            copy["remaining"].append("unavailable_role_pass")
        for bundle in (prev,reviewed,events,current):
            bundle["facts"].append(deepcopy(copy))
    admitted=[f for f in current["facts"] if f.get("action",{}).get("action_id") in preview["action_nodes"]]
    require(len(admitted)==len(preview["action_nodes"]),"Graph membership drift")
    return dict(initial=base,roles=prev,recheck=reviewed,events=events,scope=current,
                admitted=dict(current,facts=admitted)),preview,bypass


def signature(e):
    return e["kind"],tuple(e["focus"])


def group_match(bundle,sid,event,probe,allowed=None):
    facts=[f for f in bundle["facts"] if f["sample_id"]==sid and f.get("action")
           and (f["fact"]["kind"],(scope.head(f)["start"],scope.head(f)["end"],scope.head(f)["text"]))==signature(event)
           and (allowed is None or scope.aid(f) in allowed)]
    expected=list(map(tuple,probe["members"]))
    covered=0
    exact=False
    for f in facts:
        terms={(d["start"],d["end"],d["text"]) for d in bundle["role_decisions"] if
               d["action_id"]==scope.aid(f) and d["role"]=="条件" and d["status"]=="applies"}
        covered=max(covered,len(set(expected)&terms))
        for gid in f["action"]["group_ids"]:
            g=bundle["groups"][gid]
            if g["axis"]!="conditions" or g["logic"]!=probe["logic"] or scope.aid(f) not in g["members"]:
                continue
            items=[(t["start"],t["end"],t["text"]) for t in g["alternatives"]]
            exact |= items==expected and set(expected)<=terms
    return dict(found=bool(facts),covered=covered,total=len(expected),passed=exact and len(facts)==1)


def probes(reference,rows,bundle,allowed=None):
    by_id={r["sample_id"]:r for r in rows}
    samples={s["sample_id"]:s for s in reference["samples"]}
    results=[]
    for item in reference["probes"]:
        sid=item["sample"]
        r=by_id[sid]
        expected=[samples[sid]["reference"][i] for i in item["indices"]]
        details=[]
        if item["test"]=="group":
            details=[group_match(bundle,sid,e,item,allowed) for e in expected]
            passed=all(d["passed"] for d in details)
        elif item["test"]=="actions":
            passed=Counter(map(signature,r["predicted"]))==Counter(map(signature,expected))
        else:
            require(item["test"]=="field","Invalid probe")
            key=item["role"]
            passed=True
            for event in expected:
                hits=[e for e in r["predicted"] if signature(e)==signature(event)]
                passed &= len(hits)==1 and Counter(map(tuple,event[key]))==Counter(map(tuple,hits[0][key]))
        results.append(dict(item,passed=passed,details=details))
    return results


def analyze(plan,base,actions,roles,usage):
    panel=json.loads(v.PANEL.read_bytes())
    labels=json.loads(v.LABELS.read_bytes())
    bundles,preview,bypass=pipeline(plan,base,roles)
    rows={k:score.evaluate(labels,bundles[k]) for k in STAGES}
    stats={k:score.summary(r) for k,r in rows.items()}
    for key in ("action","relation","complete"):
        require(len({d[key]["tp"]+d[key]["fn"] for d in stats.values()})==1,"Changed denominator")
    paired={}
    for x,y in [("roles","scope"),("initial","scope"),("roles","recheck"),("recheck","events"),("events","scope")]:
        paired[x+"_to_"+y]=dict(interval=score.paired(rows[x],rows[y]),
                                changes=audit.prev.changes(rows[x],rows[y]))
    def breakdown(key):
        tags=[s[key] for s in panel["samples"]]
        return {tag:dict(n=tags.count(tag),**{k:score.summary([r for r,val in zip(rows[k],tags,strict=True)
                if val==tag]) for k in ("roles","scope","admitted")}) for tag in sorted(set(tags))}
    current=bundles["scope"]
    checks={k:probes(labels,rows[k],bundles[k],preview["action_nodes"] if k=="admitted" else None)
            for k in ("roles","events","scope","admitted")}
    report=dict(stats=stats,paired=paired,samples=len(plan),usage=usage,unavailable=bypass,
                section=breakdown("section"),group=breakdown("group"),probes=checks,
                actions_in_preview=len(preview["action_nodes"]),rules=dict(Counter(
                    d["rule"] for d in current["scope_changes"])),
                lock=p.sha(v.LOCK.read_bytes()),ledgers={q.name:p.sha(q.read_bytes()) for q in (run.A_DB,run.R_DB)})
    for name,obj in (("动作记录",actions),("角色记录",roles),("动作证据",base),("旧版角色证据",bundles["roles"]),
                     ("作用范围证据",current),("候选子图",preview),("分阶段评分",rows),("独立评估统计",report)):
        run.b.write_json(v.OUT/(name+".json"),obj)
    return report


if __name__=="__main__":
    report=analyze(*asyncio.run(run.run()))
    for k,r in report["stats"].items():
        print(k,[r[field]["f1"] for field in ("action","relation","complete")])
    print(report["paired"]["roles_to_scope"])
    print("probes",[(k,sum(z["passed"] for z in a)) for k,a in report["probes"].items()])
