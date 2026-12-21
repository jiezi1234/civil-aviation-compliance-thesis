"""Replay the development revision after H. Never report either reused group as a new test."""
import argparse
from collections import Counter
from pathlib import Path

import caac_clause_current as current
import caac_clause_inputs as inputs
import caac_clause_study as study
from caac_whole_tasks import ctx,sg,ensure


def regression(tag):
    run=study.run
    run.validate_h()
    frozen=study.file(tag,"逐片候选")
    old=ctx.read(frozen)["results"]
    main=ctx.read(run.raw_path(tag+"读"))["replies"]
    local=ctx.read(run.raw_path(tag+"核"))["replies"]["inspect"]
    changes={}
    actions={}
    history={}
    cases={}
    for sid,c in sorted(run.packets(tag).items()):
        raw=(*inputs.raw_pair(main,sid),local.get("check-"+sid))
        d=current.infer(c,sid,*raw)
        ensure(d["revision"]["frozen_sha256"]==sg.digest(sg.pack(old[sid])),"First candidate changed")
        ensure(d["tree"]==old[sid]["tree"] and d["readings"]==old[sid]["readings"]
               and d["recheck"]==old[sid]["recheck"],"Altered response or input")
        history[sid]=old[sid]["stages"]["final"]
        cases[sid]=d["case"]
        actions[sid]=study.mt.projection(d["case"])
        if d["revision"]["edits"]:
            changes[sid]=dict(revision=d["revision"],case=d["case"],coverage=d["coverage"])
        else:
            ensure(d["case"]==old[sid]["case"] and d["coverage"]==old[sid]["coverage"],"Unlogged revision")
    n=study.gate.block_release(dict(cases=cases,issued=0,authority="draft_only"))
    labels={rec["sample_id"]:rec["reference"] for rec in ctx.read(study.paths(tag)[1])["samples"]}
    stages=dict(first=history,final=actions)
    grades=study.mt.score(labels,stages)
    for k,v in stages.items():
        for sid,r in v.items():
            grades["cases"][sid][k]["extra"]=study.ge.extra(labels[sid],r)
    grades["diagnostics"]={k:study.ge.detail([grades["cases"][s][k]["extra"]for s in labels])for k in stages}
    study.audit.recount(labels,stages,grades)
    ensure(ctx.read(study.file(tag,"配对评估"))["grades"]["totals"]["final"]==grades["totals"]["first"],
           "Original score changed")
    return dict(scope="development_replay_only",tag=tag,version=current.VERSION,authority="draft_only",issued=0,
                calls=0,cards=n,changes=changes,grades=grades,deltas=study.changes(labels,stages,"first"),
                files={p.name:sg.file_sha(p)for p in (frozen,run.FREEZE,study.paths(tag)[1],
                                      Path(current.__file__),Path(__file__))})


def run(save=False):
    for tag in ("G","H"):
        value=regression(tag)
        path=study.file(tag,"修正回放")
        if save:
            ctx.freeze(path,value)
        ensure(sg.pack(ctx.read(path))==sg.pack(value),"Development result changed")
        print(tag,value["cards"],list(value["changes"]),value["deltas"]["action"]["counts"],
              [value["grades"]["totals"]["final"][k]["f1"]for k in study.METRICS])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save",action="store_true")
    run(parser.parse_args().save)
