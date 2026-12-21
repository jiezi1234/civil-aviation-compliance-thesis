"""First-pass G scoring. Every model answer is read from the same audited cumulative journal."""
from contextlib import closing
from collections import Counter

import caac_general_predict as pred
import caac_general_reference as reference
import caac_general_eval as ge
import caac_general_run as driver
import caac_whole_cost as costs
import caac_whole_metrics as mt
import caac_whole_review as rv
import caac_general_controls as ctrl
from caac_general_lock import ROOT, ctx, sg, ensure

REPORT = ROOT / "08-独立文件首次成绩.json"
COST = ROOT / "08-调用核算.json"
GRADES = ("whole","blind","final")


def validate_controls(cases, probe_keys, replies):
    ensure(set(probe_keys)==set(replies),"Unpaired contrast")
    controls=ctx.read(reference.CONTROLS)
    ensure(ctrl.build(cases)==controls,"Unexpected questions")
    checks=[]
    for uid,(sid,positive) in sorted(probe_keys.items()):
        c = cases[sid]
        question=controls[sid]
        ballots, other=rv.ballots(c,replies[uid],{1:"case"})
        vote=ballots["case"]
        target=question["evidence"]
        overlap=any(x["source"]=="T" and rv.dec.overlaps(x["span"],target) for x in vote["evidence"])
        ensure(all(x["source"]=="T" for x in vote["evidence"]) or not vote["usable"], "Cross-source control quote")
        checks.append(dict(id=uid,sid=sid,truth=positive,vote=vote,overlap=overlap,unexpected=other,
                           answer=question["positive" if positive else "negative"]))
    matched={s:[r for r in checks if r["sid"]==s] for s in cases}
    ensure(all(len(v)==2 and {x["truth"] for x in v}=={True,False} for v in matched.values()),"Invalid contrast")
    def correct(rec):
        return rec["vote"]["usable"] and rec["vote"]["tag"] in (rv.GOOD if rec["truth"] else rv.BAD)
    return dict(items=checks,results=ge.decisions((r["truth"],r["vote"]) for r in checks),
                correct=sum(map(correct, checks)), with_anchor=sum(x["overlap"] for x in checks),
                paired=sum(all(map(correct,row)) for row in matched.values()),
                usable=sum(x["vote"]["usable"] for x in checks))


def events(prediction):
    return dict(whole={s:ge.raw_events(v["primary"]) for s,v in prediction["decoded"].items()},
                blind={s:ge.raw_events(v["blind"]) for s,v in prediction["decoded"].items()},
                final={s:mt.projection(draft) for s,draft in prediction["cases"].items()})


def audit_budget(jobs):
    with closing(sg.readonly(driver.LEDGER)) as db:
        record=costs.audit(db,jobs,sg.file_sha(driver.LEDGER))
        raw=driver.engine.verified(db,jobs)
        receipts={r["id"]:dict(r) for r in db.execute("SELECT id,step,sample,start,elapsed,response_id FROM calls")}
    del record["routes"]  # old helper uses historical Q/U/V/W names
    def source(job):
        if job["step"]!="inspect":
            return job["step"]
        sid=job["sid"]
        return "probe" if sid.startswith("P") else "atom" if "/" in sid else "group"
    stage={name:[j["id"] for j in jobs if source(j)==name] for name in ("whole","blind","group","atom","probe")}
    record["routes"]={k:dict(n=len(ids),amount=sum(raw[x]["spent"] for x in ids),
                             input=sum(raw[x]["usage"]["input"] for x in ids),
                             output=sum(raw[x]["usage"]["output"] for x in ids)) for k,ids in stage.items()}
    timeline=[]
    for key in (["whole","blind"],["group","atom"],["probe"]):
        ids=[k for name in key for k in stage[name]]
        if ids:
            timeline.append(dict(stages=key,begin=min(receipts[x]["start"] for x in ids),
                                 end=max(receipts[x]["start"]+receipts[x]["elapsed"] for x in ids)))
    ensure(all(a["end"]<=b["begin"] for a,b in zip(timeline,timeline[1:])), "Overlapping test phases")
    record["timeline"]=timeline
    return record


def evaluate():
    cases,jobs,probes=driver.replay()
    cost=audit_budget(jobs)
    result=pred.build()
    ensure(result==ctx.read(pred.PREDICTED), "Different candidate replay")
    pred.pipe.gate.block_release(result)
    ensure(ctx.read(reference.REFERENCE)==reference.build(), "Changed prelabels")
    pre=ctx.read(driver.PRE)
    labels=mt.reference(reference.REFERENCE,pre["files"][reference.REFERENCE.name],cases)
    candidates=events(result)
    panel=ctx.read(driver.sample.PANEL)["entries"]
    families={x["id"]:x["family"] for x in panel}
    strata={x["id"]:x["stratum"] for x in panel}
    grades=ge.grade(labels,candidates,families,strata)
    def subgroup(group):
        ids=[e["id"] for e in panel if e["channel"]==group]
        return dict(sids=ids,**mt.score({s:labels[s] for s in ids},candidates)["totals"])
    by_origin={origin:subgroup(origin) for origin in sorted({e["channel"] for e in panel})}
    checks=validate_controls(cases,probes,ctx.read(driver.RECORDS[2])["replies"]["inspect"])
    audit=ge.raw_audit(labels,{s:v["primary"] for s,v in result["decoded"].items()},
                       result["review"]["second"]["votes"])
    counts=Counter({k:sum(len(e[k]) for xs in labels.values() for e in xs) for k in ge.ROLES})
    raw=ctx.read(driver.RECORDS[0])["replies"]
    response_status={}
    for channel,which in (("whole","primary"),("blind","blind")):
        response_status[channel]={}
        for sid,entry in raw[channel].items():
            output=result["decoded"][sid][which]
            try:
                clean_empty=rv.inspect.parse(entry["text"])=={"rules":[]}
            except sg.Invalid:
                clean_empty=False
            response_status[channel][sid]=dict(finish=entry["usage"]["finish"],empty_list=clean_empty,
                                              rules=len(output["rules"]),issues=output["issues"])
    receipts=[*driver.PLANS,*driver.RECORDS,driver.PRE,driver.DRIVER,pred.PREDICTED,driver.LEDGER]
    return dict(original=driver.src.STUDY, file_shas={p.name:sg.file_sha(p) for p in receipts},
                cases=len(cases), families=len(set(families.values())), references=pre["actions"],
                ref_roles=dict(counts), roles=sum(counts.values()), grades=grades, by_origin=by_origin,
                decoder=response_status, reviewer=checks, raw_strict_proxy=audit, triage=result["triage"],
                decision_changed_projection=result["changed_with_votes"],
                authority="assistant_prelabel_only", issued=0), cost


if __name__=="__main__":
    data, fees=evaluate()
    ctx.freeze(REPORT,data)
    ctx.freeze(COST,fees)
    mt.short(data["grades"])
    print(data["reviewer"]["results"],data["raw_strict_proxy"],data["triage"])
    print("paid",fees["paid"]/fees["scale"],"calls",fees["calls"],sg.file_sha(REPORT))
