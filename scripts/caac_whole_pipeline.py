"""Offline inference and review. No dependency on pre-labels, benchmarks or the paid ledger.

Use --unit to print the evidence packet and the two first-read request bodies.
Supply a saved JSON response via --primary, --blind, --group-checks or --act-checks for
an ad hoc replay. No option in this interface can publish a rule or make a paid call.
"""
from argparse import ArgumentParser
from contextlib import closing
from pathlib import Path

import caac_whole_tasks as task
import caac_whole_inspect as inspect
import caac_whole_decode as decode
import caac_whole_review as review
import caac_whole_fuse as fuse
import caac_whole_roles as typed
import caac_whole_structure as structure
import caac_whole_envelope as envelope
import caac_whole_gate as gate
import caac_whole_layers as layers
import caac_whole_reread as reread
import caac_whole_references as references
from caac_whole_tasks import ctx, sg, ensure


def packet(uid):
    with closing(sg.readonly()) as db:
        ensure(sg.logical_sha(db) == ctx.gate.SOURCE_SHA, "Source graph changed")
        row = sg.get_clause(db, uid)
        base=ctx.case(db,row)
        if sg.CITE.search(row["body_text"]):
            return references.restrict(base,references.get(db,row))
        return base


def project(c, primary, typed_clause):
    structured = structure.process(c, typed_clause, primary)
    data = envelope.revise(c, structured, primary)
    if c.get("reference_regions"):
        data["reference_regions"]=c["reference_regions"]
    for issue in c.get("reference_holds",[]):
        data["source_warnings"].append(dict(reason="reference_scope_unresolved",token=issue["span"],
                                              details=issue))
    data["group_evidence"] = {}
    for r in primary["rules"]:
        # The root group may consist entirely of scope clauses. Its citations and role
        # evidence still survive even if no separate business action is retained.
        data["group_evidence"][r["id"]] = {k:r[k] for k in
            ("ref","link","s","cond","exc","cue","via","m","join","op","index","issues")}
    for card in data["cards"]:
        card["triage"] = gate.triage(data,card)
        card["claim_sha"] = sg.digest(sg.pack(card))
    return data


def import_text(text):
    """Each optional offline response is untrusted. Quotes and identifiers are checked later."""
    return dict(id=sg.digest(text), text=text, usage={"finish":"stop"})


def infer(c, sid, proposal, blind=None, group=None, atom=None):
    """Run a new clause through the identical source gates without relying on historical candidates."""
    primary = decode.decode(c,sid,proposal)
    other = decode.decode(c,sid,blind) if blind else {"issues":["absent"],"rules":[]}
    references.filter_evidence(c,primary)
    references.filter_evidence(c,other)
    groups = {r["id"]:"rule/"+r["id"] for r in primary["rules"]}
    actions = {a["id"]:"act/"+a["id"] for r in primary["rules"] for a in r["acts"]}
    def check(request, keys):
        if not keys:
            return {}, []
        return review.ballots(c,request or import_text('{"checks":[]}'),keys)
    first, e1 = check(group,groups)
    second, e2 = check(atom,actions)
    references.check_votes(c,first)
    references.check_votes(c,second)
    draft = fuse.clause(c,primary,other,[],first,second)
    final = project(c,primary,typed.retype(draft))
    result=dict(case=final, additional_scope=layers.view(final),
                decode=dict(primary=primary, blind=other), unpaired_checks=e1+e2,
                rule_ids=sorted(groups), act_ids=sorted(actions), issued=0, authority="draft_only")
    if "reference_lookup" in c:
        result["reference_lookup"]=c["reference_lookup"]
    return result


def preview(c, sid):
    data = ctx.material(c)
    if c.get("reference_regions"):
        data["仅引用下列区间内原文，位置从0起且不含右端"]={
            key:[dict(触发=r["trigger"][2],允许区间=[s[:2] for s in r["regions"]]) for r in pieces]
            for key,pieces in c["reference_regions"].items()}
    if not c["context"]:
        data = {k:v for k,v in data.items() if k in ("标题","T")}
    n = min(3950, 1150 + len(data["T"])*14)
    jobs = [task.request(sid,step,prompt+"\n"+task.SCHEMA,data,n) for step,prompt in
            (("whole",task.EXTRACT),("blind",task.BLIND))]
    estimated = [task.reserve(j) for j in jobs]
    return dict(case=c, requests=jobs, estimate=sum(estimated)/task.SCALE, dispatched=False,
                issued=0, authority="source_only")


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--unit", required=True, help="Exact clause version unit_id")
    for name in ("primary", "blind", "group-checks", "act-checks"):
        p.add_argument("--"+name, type=Path, help="Offline UTF-8 JSON response")
    group=p.add_mutually_exclusive_group()
    group.add_argument("--review-form",action="store_true",help="Opinion-free revised claims")
    group.add_argument("--review-blank",action="store_true",help="Blank checks for the revised claims")
    group.add_argument("--review-reply",type=Path,help="Offline reply to the revised claims")
    args=p.parse_args()
    c = packet(args.unit)
    sid = "manual-" + sg.digest(args.unit)[:14]
    def read(path):
        ensure(path.is_file() and path.stat().st_size<=240000, "Not a response file")
        text = path.read_text(encoding="utf-8-sig")
        inspect.parse(text)
        return import_text(text)
    if args.primary:
        result = infer(c,sid,read(args.primary),*[read(x) if x else None for x in
                                                (args.blind,args.group_checks,args.act_checks)])
        if args.review_form or args.review_blank or args.review_reply:
            form=reread.current(result["case"])
            ensure(form["records"],"No anchored claims to review")
            if args.review_reply:
                result=reread.validate(form,inspect.parse(read(args.review_reply)["text"]))
            else:
                result=form if args.review_form else reread.blank(form)
    else:
        ensure(not any((args.blind,args.group_checks,args.act_checks,args.review_form,
                        args.review_blank,args.review_reply)), "Specify a primary response first")
        result = preview(c,sid)
    print(sg.pack(result))


if __name__=="__main__":
    main()
