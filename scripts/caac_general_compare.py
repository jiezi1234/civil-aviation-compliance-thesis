"""Post hoc diagnostic. Same frozen cold-start extractor, old covered files vs first G run."""
from statistics import median
import caac_whole_archive as old
import caac_general_predict as pred
import caac_general_score as score
import caac_general_run as driver
from caac_general_lock import ROOT, ctx, sg, ensure
from caac_whole_archive import mt, pipeline, task

OLD_SHA="6d8980f33356aed9e89ed965a00c32607519fd069853703e788feb9c2abcc44d"
REPORT=ROOT/"09-同程序历史回放对照.json"


def historical():
    ensure(sg.file_sha(old.OUT)==OLD_SHA,"Different historical archive")
    checksums=ctx.read(old.OUT)["inputs"]
    plans=[
        ("Q",ctx.CONTEXT,task.RAW,mt.fourth.LABELS,mt.LABEL),
        ("V",old.V.CONTEXT,old.V.FIRST,old.V.REFERENCE,mt.V),
        ("W",old.W.CONTEXT,old.W.RAW,old.W.LABELS,old.transfer.SEALS[old.W.LABELS])]
    for tag,packets,raw,references,sha in plans:
        for f in (packets,raw):
            ensure(sg.file_sha(f)==checksums[f.name],"Changed historical input")
        cases=ctx.read(packets)
        if tag=="Q":
            cases={s:c for s,c in cases["cases"].items() if s.startswith("Q")}
        yield tag,cases,ctx.read(raw)["replies"],mt.reference(references,sha,cases)
    rows=ctx.read(score.reference.REFERENCE)["samples"]
    yield "G",ctx.read(driver.sample.PACKETS),ctx.read(driver.RECORDS[0])["replies"],{
        x["sample_id"]:x["reference"] for x in rows}


def generate():
    labels,events,papers,matched = {},{k:{} for k in score.GRADES},{},[]
    current=score.events(ctx.read(pred.PREDICTED))
    report=ctx.read(score.REPORT)
    for tag,sources,records,refs in historical():
        ensure(set(sources)==set(refs) and not set(labels).intersection(refs),"Paired labels missing")
        labels.update(refs)
        for sid,c in sorted(sources.items()):
            pairs=[records[k][sid] for k in ("whole","blind")]
            jobs=pipeline.preview(c,sid)["requests"]
            # This explicitly detects any change to model, prompt, visibility rules or token budget.
            if all(r["id"]==j["id"] for j,r in zip(jobs,pairs,strict=True)):
                matched.append(sid)
            else:
                continue
            r=pipeline.infer(c,sid,*pairs)
            ensure(r["issued"]==0 and r["authority"]=="draft_only","Historical release")
            for k,field in (("whole","primary"),("blind","blind")):
                events[k][sid]=score.ge.raw_events(r["decode"][field])
            events["final"][sid]=mt.projection(r["case"])
            papers[sid]=dict(size=len(c["T"]["span"][2]),context=len(c["context"]),
                             references=len(refs[sid]),sha=c["T"]["file_sha256"])
            if tag=="G":
                ensure(all(current[k][sid]==events[k][sid] for k in current),"Grades changed by review")
    ensure(len(labels)==69 and sum(s.startswith("G") for s in matched)==30, "Unexpected replay size")
    ensure(len({x["sha"] for x in papers.values()})==len(papers),"Repeated file hash")
    def metrics(ids):
        subset={s:labels[s] for s in ids}
        g=mt.score(subset,events)
        return dict(n=len(ids),actions=sum(map(len,subset.values())),median_chars=median(papers[s]["size"] for s in ids),
                    no_actions=sum(not x for x in subset.values()), roles=sum(len(e[k]) for rows in subset.values()
                    for e in rows for k in score.ge.ROLES),totals=g["totals"], sids=sorted(ids))
    compare={k:metrics([s for s in matched if s[0]==k]) for k in "QVWG" if any(s.startswith(k) for s in matched)}
    ensure(compare["G"]["totals"]==report["grades"]["totals"],"Different G score")
    compare["seen"]=metrics([s for s in matched if s[0]!="G"])
    lo,hi=min(papers[s]["size"] for s in compare["G"]["sids"]),max(papers[s]["size"] for s in compare["G"]["sids"])
    for k in ("seen","G"):
        ids=[s for s in compare[k]["sids"] if lo<=papers[s]["size"]<=hi and papers[s]["references"]>0]
        compare[k+"_positive_in_length_band"]=metrics(ids)
    return dict(study=driver.src.STUDY, first_sha=sg.file_sha(score.REPORT), historic=OLD_SHA,
                status="posthoc_not_a_controlled_causal_effect", without_prior=True, without_votes=True,
                band=[lo,hi],excluded=sorted(set(labels)-set(matched)),rows=papers,groups=compare)


if __name__=="__main__":
    item=generate()
    ctx.freeze(REPORT,item)
    print("Not comparable", item["excluded"])
    for k,x in item["groups"].items():
        print(k,x["n"],x["actions"],x["roles"],x["median_chars"],x["no_actions"],
              [[v[t]["f1"] for t in score.ge.METRICS] for name,v in x["totals"].items()])
