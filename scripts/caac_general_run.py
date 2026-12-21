"""One cumulative G journal. Live calls require --live and a previously registered request plan."""
import argparse
import asyncio
from contextlib import closing
import os
from pathlib import Path

import caac_general_sources as src
import caac_general_sample as sample
import caac_whole_pipeline as pipe
import caac_whole_validation as val
import caac_whole_tasks as task
import caac_whole_run as engine
from caac_general_lock import CODE, ROOT, REG, ctx, sg, ensure

PRE = ROOT / "04-标注登记.json"
PRE_SHA = "7956887ee1f8eeca2150a5ec41b935f9d6dbe07d4a3a1c4e57e5cc352aa67775"
DRIVER = ROOT / "05-执行登记.json"
LEDGER = ROOT / "首次验证累计账本.sqlite3"
PHASES = ("read","review","probe")
LABELS = ("05-初读", "06-复核", "07-正反题")
PLANS = [ROOT / (p+"请求锁.json") for p in LABELS]
RECORDS = [ROOT / (p+"回复.json") for p in LABELS]


def inputs():
    """Validate source and label hashes. No label content read to construct production jobs."""
    src.manifest()
    ensure(sg.file_sha(PRE)==PRE_SHA, "Label registration changed")
    seal = ctx.read(PRE)
    ensure(seal["study"]==src.STUDY and set(seal["panel"])=={p.name for p in sample.INPUTS},
           "Incomplete registration")
    for p in sample.INPUTS:
        ensure(sg.file_sha(p)==seal["panel"][p.name], "Changed sample component")
    ensure(sample.plan()==ctx.read(sample.PROTOCOL), "Sampling code changed")
    for f, digest in seal["files"].items():
        path=(CODE if f.endswith(".py") else ROOT) / f
        ensure(sg.file_sha(path)==digest, "Changed reference artifact")
    return ctx.read(sample.PACKETS)


def questions(cases):
    """Separate single-question requests. Truth, evidence and sibling proposition are never shown."""
    controls = ctx.read(ROOT / "04-正反命题.json")
    ensure(set(controls)==set(cases), "Unpaired controls")
    work, mapping = [], {}
    for sid, c in sorted(cases.items()):
        pair=controls[sid]
        for flag in ("positive","negative"):
            payload = dict(T=c["T"]["span"][2], 题目=[dict(id=1,问题=pair["question"],说法=pair[flag])])
            name = "P"+sg.digest(sg.pack(payload))[:16]
            mapping[name]=[sid, flag=="positive"]
            work.append(task.request(name,"inspect",val.focus.PROMPT,payload,565))
    ensure(len(mapping)==len(work)==2*len(cases), "Probe collision")
    return sorted(work,key=lambda j:j["sid"]),mapping


def jobs_for(n, cases):
    if n==0:
        return [j for sid,c in sorted(cases.items()) for j in pipe.preview(c,sid)["requests"]],{}
    if n==1:
        return val.control_jobs(cases,ctx.read(RECORDS[0]))
    ensure(n==2,"No such phase")
    return questions(cases)


def execution():
    return dict(study=src.STUDY, labels=PRE_SHA, file_sha=sg.file_sha(Path(__file__)),
                phases=list(PHASES), input_sha=sg.file_sha(sample.PACKETS),
                cap=task.CAP, scale=task.SCALE, model_options=ctx.read(REG)["options"],
                previous=False, controls_return_to_extractor=False, authority="draft_only")


def manifest(n, work, mapping):
    keys = {j["step"]+"/"+j["sid"]:j["id"] for j in work}
    ensure(len(keys)==len(work)==len(set(keys.values())), "Duplicated request")
    return dict(driver=sg.file_sha(DRIVER), phase=PHASES[n], ids=keys,
                dependencies={f.name:sg.file_sha(f) for f in RECORDS[:n]}, count=len(work),
                ordered=sg.digest(sg.pack(work)), mapping=sg.digest(sg.pack(mapping)),
                maximum=max((task.reserve(j) for j in work),default=0))


def prepare(n, register=False):
    cases=inputs()
    if register and n==0 and not DRIVER.exists():
        ensure(not any(f.exists() for f in [*PLANS,*RECORDS,LEDGER]),"Late driver registration")
        ctx.freeze(DRIVER,execution())
    ensure(ctx.read(DRIVER)==execution(),"Changed driver")
    before=[]
    for i in range(n+1):
        work,mapping=jobs_for(i,cases)
        obj=manifest(i,work,mapping)
        if register and i==n and not PLANS[i].exists():
            ensure(not any(p.exists() for p in RECORDS[i:]+PLANS[i+1:]), "Late request registration")
            if i==0:
                ensure(not LEDGER.exists(),"Prior requests present")
            else:
                with closing(sg.readonly(LEDGER)) as db:
                    engine.verified(db,before)
            ctx.freeze(PLANS[i],obj)
        ensure(ctx.read(PLANS[i])==obj, "Request drift")
        if i==n:
            return cases,before,work,mapping
        with closing(sg.readonly(LEDGER)) as db:
            ensure(engine.snapshot(db,work,PLANS[i])==ctx.read(RECORDS[i]),"Prior reply drift")
        before.extend(work)


def replay():
    cases,before,work,probes=prepare(2)
    with closing(sg.readonly(LEDGER)) as db:
        sg.check_db(db)
        engine.verified(db,before+work)
        ensure(ctx.read(RECORDS[2])==engine.snapshot(db,work,PLANS[2]),"Controls changed")
    return cases,before+work,probes


def stage(n,register=False,live=False):
    ensure(not (register and live),"Separate registration and execution required")
    cases,before,work,mapping=prepare(n,register)
    print(PHASES[n],len(work),sg.file_sha(PLANS[n]),"max_yuan",ctx.read(PLANS[n])["maximum"]/task.SCALE,
          flush=True)
    if register:
        return
    if live:
        with task.batch.exclusive(ROOT / "driver.lock"):
            ensure(LEDGER.exists() or n==0 and not any(x.exists() for x in RECORDS+PLANS[1:]),
                   "Do not redispatch without a complete journal")
            ensure(not any(p.exists() for p in PLANS[n+1:]+RECORDS[n:]),"Stage already sealed")
            with closing(task.flash.ledger(LEDGER)) as db:
                try:
                    asyncio.run(engine.live(db,work,before))
                except task.flash.Stopped as exc:
                    raise SystemExit("Stopped: "+str(exc)+" "+str(task.flash.totals(db))) from None
    with closing(sg.readonly(LEDGER)) as db:
        sg.check_db(db)
        if not any(p.exists() for p in PLANS[n+1:]):
            engine.verified(db,before+work)
        record=engine.snapshot(db,work,PLANS[n])
        if live:
            ctx.freeze(RECORDS[n],record)
        ensure(ctx.read(RECORDS[n])==record,"Reply drift")
        print({k:v for k,v in record.items() if k!="replies"})
        print("cumulative yuan",task.flash.totals(db)[0]/task.SCALE,"digest",sg.file_sha(RECORDS[n]))


if __name__=="__main__":
    if os.name!="nt":
        os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=PHASES)
    opt=p.add_mutually_exclusive_group()
    opt.add_argument("--register",action="store_true")
    opt.add_argument("--live",action="store_true")
    args=p.parse_args()
    stage(PHASES.index(args.phase),args.register,args.live)
