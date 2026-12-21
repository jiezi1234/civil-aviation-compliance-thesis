"""Check both studies from original packets and journal, without using API keys or generating any requests."""
from collections import Counter
from contextlib import closing
import re

import caac_clause_run as run
import caac_clause_holdout as hold
import caac_clause_study as study
from caac_whole_tasks import sg,ctx,ensure


def verify_journal():
    jobs=[]
    sets={}
    for step in run.STEPS:
        work=run.requests(step)
        plan=run.plan_path(step)
        ensure(ctx.read(plan)==run.manifest(step,work),"Request set changed: "+step)
        sets[step]=work
        jobs.extend(work)
    ensure(len({j["id"]for j in jobs})==len(jobs),"A request was reused")
    with closing(sg.readonly(run.LEDGER)) as db:
        sg.check_db(db)
        run.engine.verified(db,jobs)
        for step,work in sets.items():
            bound=run.engine.snapshot(db,work,run.plan_path(step))
            ensure(bound==ctx.read(run.raw_path(step)),"Stored response differs from journal")
        paid,held=run.flash.totals(db)
        ensure(paid==sum(study.cost(tag)["increment"] for tag in ("G","H")) and not held,"Budget mismatch")
    return dict(calls=len(jobs),spent=paid,held=held,scale=run.SCALE,limit=run.CAP)


def independent(tag):
    record=ctx.read(study.file(tag,"逐片候选"))
    raw=run.packets(tag)
    ensure(set(raw)==set(record["results"]) and record["issued"]==0,"Changed sample set")
    counts=Counter()
    for sid,r in record["results"].items():
        src=raw[sid]["T"]
        t=src["span"][2]
        f=r["coverage"]["forward"]
        b=r["coverage"]["reverse"]
        rows=r["coverage"]["decisions"]
        cards={v["id"]:v for v in r["case"]["cards"]}
        ensure(r["case"]["source"]==src and not r["case"]["released"] and
               r["authority"]=="draft_only" and not r["issued"],"Source changed")
        ensure(len(cards)==len(b)==len(r["case"]["cards"]),"Non-unique action evidence")
        ensure(set(cards)=={x["card"] for x in b},"Unknown reverse identity")
        cursor=0
        for i,x in enumerate(f,1):
            a,z,text=x["span"]
            ensure(a==cursor and t[a:z]==text and z>a and x["i"]==i,"Coverage gap")
            cursor=z
            for ident in x["actions"]:
                h=cards[ident]["event"]["focus"]
                ensure(a<=h[0]<h[1]<=z and t[h[0]:h[1]]==h[2],"Invalid forward claim")
            ensure(set(x["linked"])<=set(cards),"Reference to unknown candidate")
        ensure(cursor==len(t) and Counter(y for x in f for y in x["actions"])==Counter(cards.keys()),
               "Coverage count mismatch")
        for back in b:
            c=cards[back["card"]]
            e=c["event"]
            ensure(not (back["accepted_as_fact"] or c["triage"]["publish"] or c["human_approval"]
                       or c["version_approval"]),"Unreviewed promotion")
            ensure(back["focus"]==e["focus"] and back["unit_id"]==src["unit_id"] and
                   back["body_sha256"]==src["body_sha256"],"Evidence mismatch")
            if c["exemption"]:
                ensure(e["mode"] not in ("禁","应"),"Lost exemption")
            if c["parent"]:
                ensure(c["parent"] in cards and not c["standalone"],"Detached subordinate")
            if c["group_id"]:
                ensure(not c["standalone"],"Standalone group member")
        for g in r["case"]["groups"]:
            ensure(set(g["members"])<=set(cards) and len(g["members"])>=2,"Empty group")
            for edge in g["links"]:
                for item in edge["evidence"]:
                    if item["origin"]=="literal" and item["op"]=="或":
                        ensure(g["operator"] in ("或","复合"),"Explicit alternative turned into conjunction")
        for k,v in r["readings"].items():
            ensure(v["request_bound"],"Unbound input")
            actual=[x["row"] for x in rows if x["channel"]==k]
            ensure(sorted(actual)==list(range(1,(v["raw_count"] or 0)+1)),"Missing decision")
        if r["coverage"]["empty"]=="explicit_empty":
            ensure(not cards and all(x["state"]=="explained" for x in f),"Unknown treated as empty")
        counts.update(dict(clauses=1,fragments=len(f),cards=len(b),decisions=len(rows),characters=len(t)))
    return dict(counts)


def verify():
    run.check_origin()
    g=ctx.read(run.HISTORY/"10-归档摘要.json")
    for f,digest in g.items():
        ensure(sg.file_sha(sg.ROOT/f)==digest,"Archived G file changed: "+f)
    hold.frozen()
    run.validate_h()
    hold.select(False)
    hold.labels()
    journal=verify_journal()
    print("inventory",len(g),"journal",journal,flush=True)
    for tag in ("G","H"):
        report=study.study(tag)
        print(tag,independent(tag),"F1",
              [report["grades"]["totals"]["final"][k]["f1"] for k in study.METRICS],flush=True)
    for p in run.ROOT.glob("*.json"):
        ensure(not re.search(rb"sk-[A-Za-z0-9_-]{20,}",p.read_bytes()),"Unexpected credential pattern")
    print("Verified. Issued 0.")


if __name__=="__main__":
    verify()
