"""Replay an existing study, then compare against a separate, already sealed reference."""
import argparse
from collections import Counter
from pathlib import Path
import caac_clause_pipeline as pipe
import caac_clause_inputs as inputs
import caac_clause_run as run
import caac_clause_scope as scope
import caac_general_eval as ge
import caac_general_verify as audit
import caac_whole_gate as gate
import caac_whole_metrics as mt
from caac_whole_tasks import sg, ctx, ensure

NAMES=("baseline",*pipe.STAGES)
METRICS=ge.METRICS


def file(tag,suffix):
    ensure(tag in ("G","H"),"Bad tag")
    return run.ROOT/(tag+"-"+suffix+".json")


def paths(tag):
    if tag=="G":
        return run.HISTORY/"03-独立文件清单.json",run.HISTORY/"04-独立预标注.json"
    return file(tag,"独立文件清单"),file(tag,"独立预标注")


def baseline(c,sid,replies):
    pair=[replies[k][sid] for k in ("whole","blind")]
    jobs=run.old.preview(c,sid)["requests"]
    ensure(all(x["id"]==job["id"] for x,job in zip(pair,jobs,strict=True)),"Baseline request mismatch")
    d=run.old.infer(c,sid,*pair)
    ensure(d["issued"]==0 and d["authority"]=="draft_only","Baseline not a draft")
    return mt.projection(d["case"])


def replay(tag):
    """This function does not consume event labels. Recreate every prediction from the source replies."""
    ensure(ctx.read(run.scope_path(tag))==scope.scope(tag),"Disputed scope changed")
    mac=ctx.read(run.raw_path(tag+"读"))
    local=ctx.read(run.raw_path(tag+"核"))
    reads=mac["replies"]
    checks=local["replies"].get("inspect",{})
    legacy=ctx.read(run.HISTORY/"05-初读回复.json") if tag=="G" else mac
    packets=run.packets(tag)
    previous=ctx.read(run.HISTORY/"06-冻结候选.json")["cases"] if tag=="G" else {}
    records={}
    outcomes={n:{} for n in NAMES}
    ensure(set(checks)=={"check-"+s for s in ctx.read(run.scope_path(tag))["targets"]},"Missing local read")
    for sid,c in sorted(packets.items()):
        old=baseline(c,sid,legacy["replies"])
        if previous:
            ensure(old==mt.projection(previous[sid]),"Baseline differs from archived G result")
        outcomes["baseline"][sid]=old
        raw=(*inputs.raw_pair(reads,sid),checks.get("check-"+sid))
        rec=pipe.infer(c,sid,*raw)
        ensure(all(x["request_bound"] for x in rec["readings"].values()) and not rec["local_request"],
               "Missing or unregistered reply")
        ensure(set(rec["stages"])==set(pipe.STAGES),"Incomplete stage")
        records[sid]=rec
        for name,events in rec["stages"].items():
            outcomes[name][sid]=events
    gate.block_release(dict(cases={s:x["case"] for s,x in records.items()},issued=0,authority="draft_only"))
    return dict(tag=tag,results=records,baseline=outcomes["baseline"],authority="draft_only",issued=0),outcomes


def compare(labels,outputs,meta):
    ensure(set(outputs)==set(NAMES),"Changed comparison")
    families={r["id"]:r["family"] for r in meta["entries"]}
    strata={r["id"]:r["stratum"] for r in meta["entries"]}
    ensure(len(families)==len(set(families.values()))==len(labels),"Repeated family")
    ensure(all(set(ys)==set(labels) for ys in (families,strata,*outputs.values())),"Sample mismatch")
    grades=mt.score(labels,outputs)
    per=grades["cases"]
    extra={}
    for name,pred in outputs.items():
        for s in labels:
            per[s][name]["extra"]=ge.extra(labels[s],pred[s])
        d=ge.detail([per[s][name]["extra"] for s in sorted(labels)])
        d.update(exact_cases=sum(ge.same(per[s][name]["complete"]) for s in labels),
                 positive_exact_cases=sum(bool(labels[s]) and ge.same(per[s][name]["complete"]) for s in labels),
                 action_exact_cases=sum(ge.same(per[s][name]["action"]) for s in labels))
        extra[name]=d
    groups={}
    for group in sorted(set(strata.values())):
        ids=[s for s in sorted(labels) if strata[s]==group]
        groups[group]={n:dict(sids=ids,metrics=mt.oe.aggregate({k:per[s][n][k] for k in METRICS}
                                                              for s in ids)) for n in outputs}
    grades.update(diagnostics=extra,strata=groups,uncertainty=ge.bootstrap(per,families,sorted(outputs)))
    audit.recount(labels,outputs,grades)
    return grades


def changes(labels,outputs,name):
    """Keep gains, lost true positives and newly introduced false positives separate."""
    result={}
    for field in METRICS:
        g,b,n=[audit.bag(x,field) for x in (labels,outputs[name],outputs["final"])]
        notes=dict(recovered=(g&n)-(g&b),lost=(g&b)-(g&n),new_fp=(n-g)-(b-g),removed_fp=(b-g)-(n-g),
                   remaining_fn=g-n,remaining_fp=n-g)
        result[field]=dict(counts={k:sum(v.values()) for k,v in notes.items()})
        if field=="action":
            result[field]["items"]={k:[dict(sid=s,kind=kind,span=list(span))for s,kind,span in sorted(v.elements())]
                                    for k,v in notes.items()}
    return result


def trace(records):
    states=Counter()
    decisions=Counter()
    issues=Counter()
    extras=Counter()
    stats=Counter()
    for x in records.values():
        report=x["coverage"]
        states.update(report["counts"])
        decisions.update(report["decision_counts"])
        issues.update(k for q in report["forward"] for k in q["limitations"])
        extras.update([report["empty"]])
        stats.update(dict(pieces=len(report["forward"]),actions=len(report["reverse"]),
                          questions=len(x["recheck"]),rechecked_clauses=int(bool(x["recheck"])),
                          action_groups=len(x["case"]["groups"]),lists=len(x["case"]["lists"]),
                          children=sum(bool(c["parent"]) for c in x["case"]["cards"]),
                          exemptions=sum(c["exemption"] for c in x["case"]["cards"]),
                          raw_proposals=sum((r["raw_count"] or 0) for r in x["readings"].values()),
                          rejected_rows=report["decision_counts"].get("invalid",0),
                          malformed_replies=sum(r["raw_count"] is None for r in x["readings"].values())))
    ensure(stats["pieces"]==sum(states.values()) and stats["actions"]==decisions["selected"],
           "Coverage totals drift")
    return dict(aggregate=dict(stats),states=dict(states),decisions=dict(decisions),limitations=dict(issues),
                empty=dict(extras))


def cost(tag):
    def count(raw,prefix):
        rows=[r for m in raw["replies"].values()for k,r in m.items() if k.startswith(prefix)]
        return dict(jobs=len(rows),spent=sum(r["spent"] for r in rows))
    main=ctx.read(run.raw_path(tag+"读"))
    local=ctx.read(run.raw_path(tag+"核"))
    original=ctx.read(run.HISTORY/"05-初读回复.json") if tag=="G" else main
    budget={name:count(source,prefix) for name,source,prefix in (
        ("baseline",original,tag),("new_pair",main,"v2-"),("local",local,"check-"))}
    budget["scale"]=run.SCALE
    budget["increment"]=budget["new_pair"]["spent"]+budget["local"]["spent"]+(
        budget["baseline"]["spent"] if tag=="H" else 0)
    return budget


def study(tag,save=False):
    run.check_origin()
    if tag=="H":
        run.validate_h()
    raw,predictions=replay(tag)
    p=file(tag,"逐片候选")
    if save:
        ctx.freeze(p,raw)
    ensure(ctx.read(p)==raw,"Different candidate replay")
    # Load reference only after candidate replay. Verify the source identities separately.
    panel,ref=paths(tag)
    refs=ctx.read(ref)["samples"]
    labels={r["sample_id"]:r["reference"]for r in refs}
    ensure(len(labels)==len(refs),"Duplicate label")
    for r in refs:
        src=raw["results"][r["sample_id"]]["case"]["source"]
        ensure(all(r[k]==src[k]for k in ("unit_id","body_sha256")),"Changed label identity")
    grades=compare(labels,predictions,ctx.read(panel))
    if tag=="G":
        before=ctx.read(run.HISTORY/"08-独立文件首次成绩.json")["grades"]["totals"]["final"]
        ensure(before==grades["totals"]["baseline"],"Old final numbers changed")
    result=dict(tag=tag,authority="draft_only",issued=0,scope="regression" if tag=="G" else "held_out",
                hashes={p.name:sg.file_sha(p)for p in (panel,ref,p,run.raw_path(tag+"读"),run.raw_path(tag+"核"))},
                labels="assistant_prelabel_not_independently_adjudicated",grades=grades,
                diffs={n:changes(labels,predictions,n) for n in NAMES if n!="final"},
                coverage=trace(raw["results"]),cost=cost(tag))
    path=file(tag,"配对评估")
    if save:
        ctx.freeze(path,result)
    ensure(ctx.read(path)==result,"Comparison changed")
    return result


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("tag",choices=["G","H"])
    ap.add_argument("--save",action="store_true")
    args=ap.parse_args()
    data=study(args.tag,args.save)
    for k,row in data["grades"]["totals"].items():
        print(k,*(row[m]["f1"] for m in METRICS))
    print(data["coverage"]["aggregate"],"issued",data["issued"])
