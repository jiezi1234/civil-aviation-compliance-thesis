"""Score each frozen stage against the same references, including unavailable tasks."""
import asyncio
from collections import Counter
from copy import deepcopy
import json

import caac_fourth_run as run
import caac_subject_eval as audit
import caac_subject_scope as current
import caac_third_eval as third

v,p,require=run.v,run.p,run.require
score=audit.score
v11=current.previous
v10=v11.ma
STAGES=("initial","structure","prior","current","prior_anchored","anchored","prior_graph","graph")


def pipeline(plan,base,actions,roles):
    """Every unreturned target remains in scoring. Do not invent links for missing replies."""
    represented={f["job_id"] for f in base["facts"]}
    active=[(j,s) for j,s in plan if j["job_id"] in represented]
    by_id={r["sample_id"]:r for r in roles}
    valid=[by_id.get(s,dict(sample_id=s,job_id=j["job_id"],state="hold",issues=["no_eligible_actions"],
                            links=[],rounds=[],review_status="pending")) for j,s in active]
    plain=v10.build(active,base,valid)
    prior=v11.build(active,base,[r for r in actions if r["job_id"] in represented],valid,run.R_DB)
    graph0=v11.preview(active,prior)
    audit.old.verify(active,prior,graph0)
    new=current.normalize(active,prior)
    graph1=current.preview(active,new)
    audit.verify(active,prior,new,graph1)
    bundles=dict(initial=base,structure=plain,prior=prior,current=new,
                 prior_anchored=audit.old.anchored(active,prior),anchored=audit.old.anchored(active,new),
                 prior_graph=audit.v10.admitted(prior,graph0),graph=audit.v10.admitted(new,graph1))
    require(len(bundles["graph"]["facts"])==len(graph1["action_nodes"]) and
            len(bundles["prior_graph"]["facts"])==len(graph0["action_nodes"]),"Graph membership drift")
    return bundles,graph0,graph1


def paired(x,y):
    def diff(left,right):
        a,b=[score.summary(seq)["relation"]["f1"] for seq in (left,right)]
        return round(b-a,9) if a is not None and b is not None else None
    require([s["sample_id"] for s in x]==[s["sample_id"] for s in y],"Unpaired reference")
    return dict(interval=score.paired(x,y),changes=audit.v10.old.prev.changes(x,y),
                change=diff(x,y),omit={r["sample_id"]:diff(x[:i]+x[i+1:],y[:i]+y[i+1:]) for i,r in enumerate(x)})


def analyze(plan,base,actions,roles,usage,write=True):
    panel=json.loads(v.PANEL.read_bytes())
    labels=json.loads(v.LABELS.read_bytes())
    require(len(plan)==len(actions)==len(labels["samples"])==24,"Wrong sample count")
    snapshot=deepcopy((base,actions,roles))
    bundles,g0,g1=pipeline(plan,base,actions,roles)
    require(snapshot==(base,actions,roles),"Modified earlier output")
    rows={k:score.evaluate(labels,bundles[k]) for k in STAGES}
    stats={k:score.summary(r) for k,r in rows.items()}
    for field in ("action","relation","complete",*p.LISTS[:-1]):
        require(len({d[field]["tp"]+d[field]["fn"] for d in stats.values()})==1,"Denominator changed")
    require(stats["prior"]["action"]==stats["current"]["action"],"Changed action inventory")
    comparisons={x+"_to_"+y:paired(rows[x],rows[y]) for x,y in (
        ("initial","current"),("structure","prior"),("prior","current"),
        ("prior_anchored","anchored"),("prior_graph","graph"))}
    def by(tag):
        values=[s[tag] for s in panel["samples"]]
        return {k:dict(n=values.count(k),**{stage:score.summary([r for r,y in
                zip(rows[stage],values,strict=True) if k==y]) for stage in ("prior","current","anchored","graph")})
                for k in sorted(set(values))}
    probes={}
    for stage in STAGES[1:]:
        bundle=bundles[stage]
        probes[stage]=third.probes(labels,rows[stage],bundle)
    old,new=bundles["prior"],bundles["current"]
    report=dict(samples=len(plan),usage=usage,stats=stats,paired=comparisons,section=by("section"),
        route=by("route"),group=by("group"),probes=probes,lock=p.sha(v.LOCK.read_bytes()),
        ledgers={f.name:p.sha(f.read_bytes()) for f in (run.A_DB,run.R_DB)},
        missing_action_reply=[r["sample_id"] for r in actions if r["state"]!="success"],
        unavailable_roles=sorted({s for _,s in plan}-{r["sample_id"] for r in roles if r["state"]=="success"}),
        roles_partial=[k for k,x in new["link_audit"].items() if x["state"]=="partial"],
        structures=dict(Counter(d["rule"] for d in bundles["structure"]["structure_changes"])),
        locations=dict(Counter(d["state"] for d in old["location_audit"])),
        old_nodes=len(g0["action_nodes"]),nodes=len(g1["action_nodes"]),
        hits=sorted({d["sample_id"] for d in new["subject_audit"]}),
        changed=[x["sample_id"] for x,y in zip(rows["prior"],rows["current"],strict=True) if x!=y],
        rules=dict(Counter(c["rule"] for a in new["subject_audit"] for c in a["changes"])),
        scope_conflicts=new["scope_conflicts"])
    if write:
        for name,obj in (("动作记录",actions),("角色记录",roles),("动作证据",base),
                ("结构证据",bundles["structure"]),("原版局部证据",old),("主体与条件证据",new),
                ("原版候选子图",g0),("候选子图",g1),("分阶段评分",rows),("独立评估统计",report)):
            run.batch.write_json(v.OUT/(name+".json"),obj)
    return report


if __name__=="__main__":
    report=analyze(*asyncio.run(run.run()))
    for k,r in report["stats"].items():
        print(k,[r[field]["f1"] for field in ("action","relation","complete")])
    print("v11 to v12",report["paired"]["prior_to_current"]["changes"],report["hits"])
    print("probes",[(k,sum(z["passed"] for z in a)) for k,a in report["probes"].items()])
