"""Isolated, resumable paired study driver. No keys or network unless --live is explicit."""
import argparse
import asyncio
from contextlib import closing
import os
from pathlib import Path

import caac_clause_meaning as reading
import caac_whole_pipeline as old
import caac_whole_run as engine
from caac_whole_tasks import ctx, sg, ensure, batch, flash, CAP, SCALE, reserve

ROOT=sg.DATA/"clause-functions-v1"
HISTORY=sg.DATA/"generalization-v1"
CODE=Path(__file__).resolve().parent
G_SRC=HISTORY/"03-证据包.json"
H_SRC=ROOT/"H-证据包.json"
H_REG=ROOT/"H-标注登记.json"
FREEZE=ROOT/"独立验证程序锁.json"
LEDGER=ROOT/"实验账本.sqlite3"
STEPS=("G读","G核","H读","H核")
ORIGINAL="99a5e7cfb04e5121e64eba469427eec5959e309cf9d8edd339ce111959ddb731"


def check_origin():
    reg=HISTORY/"10-归档摘要.json"
    ensure(sg.file_sha(reg)==ORIGINAL,"G provenance drift")
    original=ctx.read(reg)
    for p in (G_SRC,HISTORY/"01-程序与评价冻结.json",HISTORY/"04-独立预标注.json",
              HISTORY/"05-初读回复.json",HISTORY/"06-冻结候选.json",HISTORY/"08-独立文件首次成绩.json"):
        ensure(sg.file_sha(p)==original[p.relative_to(sg.ROOT).as_posix()],"Original evidence changed")
    for name,h in ctx.read(HISTORY/"01-程序与评价冻结.json")["files"].items():
        ensure(sg.file_sha(sg.ROOT/name)==h,"Baseline drift "+name)


def plan_path(s):
    return ROOT/(s+"-请求锁.json")


def raw_path(s):
    return ROOT/(s+"-原始回复.json")


def scope_path(tag):
    return ROOT/(tag+"-复读范围.json")


def packets(tag):
    ensure(tag in ("G","H"),"Unknown study")
    return ctx.read(G_SRC if tag=="G" else H_SRC)


def validate_h():
    for p,h in ctx.read(FREEZE)["program"].items():
        ensure(sg.file_sha(sg.ROOT/p)==h,"Frozen program changed: "+p)
    registration=ctx.read(H_REG)
    ensure(sg.file_sha(FREEZE)==registration["program"] and H_SRC.name in registration["files"]
           and "H-独立预标注.json" in registration["files"],"Incomplete H registration")
    for f,h in registration["files"].items():
        ensure(Path(f).name==f and sg.file_sha(ROOT/f)==h,"Source or label changed: "+f)


def requests(s):
    tag,stage=s
    if tag=="H":
        validate_h()
    cases=packets(tag)
    work=[]
    if stage=="读":
        for sid,c in sorted(cases.items()):
            ensure(sid.startswith(tag),"Source identifier drift")
            if tag=="H":
                work.extend(old.preview(c,sid)["requests"])
            work.extend(reading.job(c,"v2-"+sid,k) for k in ("whole","blind"))
    else:
        subset=ctx.read(scope_path(tag))
        ensure(subset["inputs"]==sg.file_sha(raw_path(tag+"读")) and
               set(subset["targets"])<=set(cases),"Recheck targets changed")
        for sid,ids in sorted(subset["targets"].items()):
            work.append(reading.job(cases[sid],"check-"+sid,"local",ids))
    return work


def manifest(s,work):
    ids={x["step"]+"/"+x["sid"]:x["id"] for x in work}
    ensure(len(ids)==len(work)==len(set(ids.values())), "Duplicate job")
    locked=[Path(__file__),Path(reading.__file__),Path(reading.tree.__file__)]
    if s.startswith("H"):
        locked.extend([H_REG,FREEZE])
    if s.endswith("核"):
        locked.append(scope_path(s[0]))
    return dict(step=s,authority="draft_only",issued=0,baseline=ORIGINAL,cap=CAP,scale=SCALE,
                inputs=sg.file_sha(G_SRC if s[0]=="G" else H_SRC),
                code={p.name:sg.file_sha(p) for p in locked},
                previous={x:sg.file_sha(raw_path(x)) for x in STEPS[:STEPS.index(s)]},
                requests=ids,ordered=sg.digest(sg.pack(work)),
                max_reservation=max(map(reserve,work),default=0))


def prepare(s,register=False):
    check_origin()
    before=[]
    for prev in STEPS[:STEPS.index(s)+1]:
        jobs=requests(prev)
        value=manifest(prev,jobs)
        plan=plan_path(prev)
        if prev==s and register and not plan.exists():
            rest=STEPS[STEPS.index(s):]
            ensure(not any(raw_path(v).exists() for v in rest) and
                   not any(plan_path(v).exists() for v in rest[1:]),"Late registration")
            if before:
                with closing(sg.readonly(LEDGER)) as db:
                    engine.verified(db,before)
            else:
                ensure(not LEDGER.exists(),"Unaccounted prior journal")
            ctx.freeze(plan,value)
        ensure(ctx.read(plan)==value,"Changed planned work")
        if prev==s:
            return before,jobs
        with closing(sg.readonly(LEDGER)) as db:
            ensure(engine.snapshot(db,jobs,plan)==ctx.read(raw_path(prev)),"Earlier results drift")
        before.extend(jobs)


def run(s,register=False,live=False):
    ensure(not(live and register),"Register separately from execution")
    ROOT.mkdir(exist_ok=True)
    before,jobs=prepare(s,register)
    plan,raw=plan_path(s),raw_path(s)
    print(s,len(jobs),sg.file_sha(plan),flush=True)
    if register:
        return
    if live:
        with batch.exclusive(ROOT/"live.lock"):
            ensure(not raw.exists() and not any(plan_path(v).exists() for v in STEPS[STEPS.index(s)+1:]),
                   "Already sealed")
            ensure(LEDGER.exists() or s==STEPS[0],"Original journal required")
            with closing(flash.ledger(LEDGER)) as db:
                try:
                    asyncio.run(engine.live(db,jobs,before))
                except flash.Stopped as error:
                    raise SystemExit("Stopped "+str(error)+" "+str(flash.totals(db))) from None
    with closing(sg.readonly(LEDGER)) as db:
        sg.check_db(db)
        if not any(plan_path(v).exists() for v in STEPS[STEPS.index(s)+1:]):
            engine.verified(db,before+jobs)
        rec=engine.snapshot(db,jobs,plan)
        if live:
            ctx.freeze(raw,rec)
        ensure(ctx.read(raw)==rec,"Journal mismatch")
        print("paid/held",flash.totals(db),"tokens",rec["tokens"],"sha",sg.file_sha(raw))


if __name__=="__main__":
    if os.name!="nt":
        os.umask(0o077)
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("phase",choices=STEPS)
    mode=ap.add_mutually_exclusive_group()
    mode.add_argument("--register",action="store_true")
    mode.add_argument("--live",action="store_true")
    args=ap.parse_args()
    run(args.phase,register=args.register,live=args.live)
