"""Replay dual reads and G judgments into draft-only candidates, independent of the score and pair answers."""
from contextlib import closing
from collections import Counter

import caac_general_run as driver
import caac_whole_review as rv
import caac_whole_pipeline as pipe
import caac_whole_metrics as mt
from caac_general_lock import ROOT, ctx, sg, ensure

PREDICTED = ROOT / "06-冻结候选.json"


def checks(cases, raw, review, mapping):
    votes=review.get("replies",{}).get("inspect",{})
    group={s:r for s,r in votes.items() if "/" not in s}
    individual={s:r for s,r in votes.items() if "/" in s}
    requests={sid:rv.inspect.items(sid,raw,{sid:{}}) for sid in cases}
    subset={s:c for s,c in cases.items() if requests[s]}
    primary = rv.first_review(subset,raw,group,{s:{} for s in subset})
    for sid in cases:
        if sid not in subset:
            primary["votes"][sid]={}
            primary["unexpected"][sid]=[]
    atomic = rv.second_review(cases,individual,mapping)
    for key,case in cases.items():
        for output in (primary,atomic):
            pipe.references.check_votes(case,output["votes"][key])
    return dict(first=primary,second=atomic,without_proposals=sorted(set(cases)-set(subset)),
                groups=rv.counts(primary["votes"],"rule"),acts=rv.counts(atomic["votes"],"act"))


def predict(cases, raw, judgments, mapping):
    ensure(all(set(raw["replies"][stage])==set(cases) for stage in ("whole","blind")), "Incomplete first stage")
    votes=checks(cases,raw,judgments,mapping)
    decoded, drafts, extra, views, differences = {}, {}, {}, {}, []
    for sid,source in sorted(cases.items()):
        proposal, other=[raw["replies"][name][sid] for name in ("whole","blind")]
        # This is the registered cold-start path. Its review arguments accept a single group of legacy
        # keys, so use its source and decoded output with the baseline split-form review adapter.
        initial=pipe.infer(source,sid,proposal,other)
        decoded[sid]=initial["decode"]
        primary, blind=decoded[sid]["primary"],decoded[sid]["blind"]
        draft=pipe.fuse.clause(source,primary,blind,[],votes["first"]["votes"][sid],
                               votes["second"]["votes"][sid])
        typed=pipe.typed.retype(draft)
        final=pipe.project(source,primary,typed)
        drafts[sid]=final
        extra[sid]=pipe.layers.view(final)
        views[sid]=dict(merged=mt.projection(draft), typed=mt.projection(typed), unchecked=mt.projection(initial["case"]))
        if mt.projection(final)!=views[sid]["unchecked"]:
            differences.append(sid)
    archive=dict(study=driver.src.STUDY, preregistration=driver.PRE_SHA, issued=0, authority="draft_only",
                 decoded=decoded, review=votes, cases=drafts, secondary=extra, intermediate=views,
                 changed_with_votes=differences)
    archive["candidate_count"]=pipe.gate.block_release(archive)
    archive["triage"]=dict(Counter(card["triage"]["route"] for d in drafts.values() for card in d["cards"]))
    return archive


def build():
    cases, before, jobs, mapping=driver.prepare(1)
    raw, review=[ctx.read(p) for p in driver.RECORDS[:2]]
    with closing(sg.readonly(driver.LEDGER)) as db:
        sg.check_db(db)
        ensure(driver.engine.snapshot(db,jobs,driver.PLANS[1])==review,"Review changed")
        if not driver.PLANS[2].exists():
            driver.engine.verified(db,before+jobs)
    return predict(cases,raw,review,mapping)


if __name__=="__main__":
    result=build()
    ctx.freeze(PREDICTED,result)
    print(sg.file_sha(PREDICTED),result["candidate_count"],result["triage"],result["changed_with_votes"])
    print(result["review"]["groups"],result["review"]["acts"],result["review"]["without_proposals"])
