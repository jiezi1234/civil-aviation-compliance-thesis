"""Full sealed reconstruction of development, isolated first reads and post-trial repairs."""
from collections import Counter
import re

import caac_whole_cost as cost
import caac_whole_firewall as firewall
import caac_whole_gate as gate
import caac_whole_holdout as isolated
import caac_whole_metrics as mt
import caac_whole_pipeline as pipeline
import caac_whole_stress as stress
import caac_whole_transfer_score as transfer
from caac_whole_pipeline import task, ctx, sg, ensure, review, fuse, typed, decode

ROOT = task.ROOT
OUT = ROOT / "全流程回放.json"
REPORT = ROOT / "全流程评价.json"
V, W = isolated.v, transfer.w


def check(path, expected):
    ensure(ctx.read(path) == expected, "Replay mismatch: " + path.name)


def verify_case(sid, clause, source):
    ensure(clause["source"] == source["T"] and clause["context"] == source["context"]
           and clause["links"] == source["links"], "Source packet mismatch")
    t = source["T"]["span"][2]
    ids = set()
    for x in clause["cards"]:
        ensure(x["claim_sha"] == sg.digest(sg.pack({k:v for k,v in x.items() if k!="claim_sha"})),
               "Candidate hash mismatch")
        ensure(all(x["source"][k]==source["T"][k] for k in ("unit_id","doc_version_id","body_sha256","file_sha256")),
               "Foreign action")
        e = x["event"]
        ensure(x["id"] not in ids and e["kind"] in ("要求","后果") and e["focus"], "Action identity")
        ids.add(x["id"])
        for p in (e["focus"],e.get("cue"),x["sentence"],*x["bodies"],*x["num"],*x["scope"]["outer"],
                  *(v for k in mt.align.ROLES.values() for v in e[k]),
                  *[v["span"] for v in x["amounts"]]):
            if p:
                sg.span(t,*p)
        ensure(not any(decode.contains(z["span"], e["focus"]) for z in clause["zones"]),
               "An excluded zone supplied an operative action")
        for a,key,b in x["supplemental"]:
            sg.span(t,*a)
            sg.span(source["context"][key]["span"][2],*b)
            ensure(any(z["ref"]==key and z["authority"]=="context_only" and z["status"]=="pending"
                       and z["trigger"][2]==a[2] for z in source["links"]), "Unsupported context path")
        for r in x["coreference"]:
            sg.span(t,*r["mention"])
            sg.span(t,*r["antecedent"])
            ensure(r["antecedent"][1] <= r["mention"][0], "Reversed antecedent")
    for x in clause["cards"]:
        if x.get("parent"):
            ensure(x["parent"] in ids and x["parent"]!=x["id"], "Missing governing action")
        ensure(set(x.get("child_ids",[])) <= ids, "Missing dependent action")
    return len(ids)


def compare_after(cases, labels):
    return mt.score(labels, {"replay":{s:mt.projection(cases[s]) for s in labels}})


def describe(data):
    result = {}
    for tag in ("Q","U","V","W","all"):
        rows = {sid:c for sid,c in data.items() if tag=="all" or sid.startswith(tag)}
        docs = {v["source"]["source_id"] for v in rows.values()}
        cards = [x for c in rows.values() for x in c["cards"]]
        links = [x for c in rows.values() for x in c["links"]]
        grounded = {(s,sg.pack(q)) for s,c in rows.items() for r in c["group_evidence"].values() for q in r["ref"]}
        result[tag] = dict(clauses=len(rows), documents=len(docs), candidates=len(cards),
                           citations=sum(x["kind"]=="citation" and bool(x["ref"]) for x in links),
                           contexts=sum(len(x["context"]) for x in rows.values()),
                           packets_with_context=sum(bool(x["context"]) for x in rows.values()),
                           model_references=len(grounded),
                           local_links=len({(x["source"]["unit_id"],sg.pack(q)) for x in cards for q in x["coreference"]}),
                           source_flags=sum(bool(c["source"]["flags"]) for c in rows.values()),
                           typed_measures=sum(len(x["amounts"]) for x in cards),
                           objections=sum(x["triage"]["disagreement"] for x in cards),
                           reasons=dict(Counter(x["triage"]["route"] for x in cards)),
                           parties=dict(Counter(x["triage"]["role"] for x in cards)),
                           record_status=dict(Counter(x["status"] for x in cards)),
                           detached=dict(Counter(x["reason"] for c in rows.values() for x in c["detached"])),
                           reanchored=sum(len(c["recovered"]) for c in rows.values()))
    return result


def rebuild():
    initial, decoded, reviews = fuse.rebuild()
    check(fuse.OUT,initial)
    check(decode.DECODED,decoded)
    check(review.AUDIT,reviews)
    check(firewall.REPORT,firewall.build(ctx.read(ctx.CONTEXT)["cases"],reviews))
    check(stress.REPORT,stress.run())
    base = typed.generate(initial)
    check(typed.TYPED,base)
    quad = ctx.read(ctx.CONTEXT)["cases"]
    before = mt.compare(quad,decoded,reviews,initial["cases"],base["cases"])
    check(mt.REPORT,before)
    trial, prior_cost = isolated.generate()
    check(isolated.TRIAL,trial)
    check(isolated.COST,prior_cost)
    other, bill = transfer.generate()
    check(transfer.TRIAL,other)
    at = ctx.read(V.CONTEXT)
    wt = ctx.read(W.CONTEXT)
    cases = {**quad,**at,**wt}
    typed_inputs = {**base["cases"],**trial["first"],**other["typed"]}
    primary = {**decoded["runs"]["whole"],**trial["predictions"]["runs"]["whole"],
               **other["predictions"]["runs"]["whole"]}
    ensure(len(cases) == 44 == len(primary), "Wrong sample size")
    final = {sid:pipeline.project(c,primary[sid],typed_inputs[sid]) for sid,c in cases.items()}
    archive = dict(inputs={p.name:sg.file_sha(p) for p in
                   (ctx.CONTEXT, V.CONTEXT, W.CONTEXT, task.RAW, task.REVIEWS, review.focus.REPLIES,
                    V.FIRST, V.SECOND, W.RAW, W.SECOND)}, version="whole-1", authority="draft_only",
                   issued=0, cases=final)
    total = gate.block_release(archive)
    ensure(sum(verify_case(s,c,cases[s]) for s,c in final.items())==total, "Invalid record count")
    qref=mt.reference(mt.fourth.LABELS,mt.LABEL,quad)
    vref=mt.reference(V.REFERENCE,mt.V,at)
    wref=mt.reference(W.LABELS,transfer.SEALS[W.LABELS],wt)
    grades = dict(development=before["development"]["totals"], ablation=before["paired"]["totals"],
                  v_first=trial["grades"]["totals"], w_first=other["grades"]["totals"],
                  q_replay=compare_after(final,qref), v_replay=compare_after(final,vref),
                  w_replay=compare_after(final,wref), additional_checkpoints=mt.u_check(final))
    meta = describe(final)
    meta["cost"] = bill
    meta["controls"] = {k:v["stats"] for k,v in reviews["tests"].items()}
    meta["controls_after"] = {k:v["stats"] for k,v in ctx.read(firewall.REPORT)["results"].items()}
    meta["stress"] = {k:v for k,v in stress.run().items() if k!="records"}
    meta["actor_recovery"] = mt.actors(mt.align.previous(quad),final,qref)
    meta["grades"] = grades
    meta["sealed_claims"] = sg.digest(sg.pack(archive))
    meta["publication"] = dict(issued=0, human_reviewed=0, version_verified=0, policy="draft_only")
    return archive, meta


if __name__=="__main__":
    dataset, report = rebuild()
    sg.save(OUT,dataset)
    sg.save(REPORT,report)
    ctx.freeze(cost.REPORT,report["cost"])
    print(sg.file_sha(OUT),report["all"])
    for g in ("q_replay","v_replay","w_replay"):
        mt.short(report["grades"][g])
