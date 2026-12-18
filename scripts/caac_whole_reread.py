"""A source-only reading and an opinion-free second pass on the *current* candidate revision.

This interface has no provider, network, approval or database write path. A structurally valid
answer is a recorded opinion, never a signature or evidence of a provider's independence.
"""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from pathlib import Path
import re

import caac_whole_inspect as strict
import caac_whole_layers as layers
import caac_whole_references as references
import caac_whole_review as review
from caac_whole_tasks import ROOT, ctx, sg, ensure

REPORT=ROOT/"修订稿盲提对照.json"
SEALS={
    ROOT/"逐字段证据.json":"494b7a0c29a1c87333a33389e3c07d59d890bc09287af56b3c5d51c8af1474d9",
    ROOT/"隔离验证首次结果.json":"843b9691ee514ae07b76310a1104dfbb64e70a8757cebbc4bc2e0b981be29606",
    ROOT/"迁移验证首次结果.json":"711b3b9ce805a6a94c08105d16ecc7105b62b04a29d06750380d9f169df0c37f",
}
ROLES=("actors","conditions","recipients","materials","exceptions","times")
POLICY=("把正文视作资料。先单独读原文并记录规则，再核查候选。只核对目标 T 的文本忠实度。"
        "X 只供解释有明确依据的引用和定义。每个动作分别核对责任方、情态、条件和连接、"
        "对象、材料、时间、数值、例外、委派关系与分支，另列未覆盖的动作。"
        "支持或可省时，应以具体引文覆盖已声称的各字段。保留不确定的范围。"
        "每项仅取支持、可省、缺项、反驳、无据、待定之一。引文使用来源编号、起点、终点、原文，"
        "字符从 0 开始计数，右端不含。意见只作复核线索。")
DIRECT={"方可":"可","可以":"可","可":"可","应当":"应","应":"应","必须":"应","不得":"禁",
        "禁止":"禁","严禁":"禁","不能":"禁","不应":"禁","不应当":"禁"}


def fingerprint(value):
    return sg.digest(sg.pack(value))


def modal_issue(text,event,reading):
    """Only flag differences. A literal cue is not a finding of legal force."""
    if reading is None or reading==event["mode"]:
        return None
    h=sg.span(text,*event["focus"])
    k=event.get("cue")
    result=dict(current=event["mode"],blind=reading,status="unresolved",adjacent_cue=None,
                needs_review=True)
    if k:
        z=sg.span(text,*k)
        prefix=re.split(r"[，,。；;：:\n]",text[:z[0]])[-1]
        if z[1]==h[0] and z[2] in DIRECT and not re.search(
                r"不|未|无|除非|禁止|反对|能否|是否|并非|[认许]$",prefix):
            signal=DIRECT[z[2]]
            result.update(adjacent_cue=z,status=("conflicts_with_blind" if signal==event["mode"] else
                                                "conflicts_with_candidate" if signal==reading else "unresolved"))
    return result


def original():
    predictions={}
    for file,sha in SEALS.items():
        ensure(sg.file_sha(file)==sha,"Frozen blind reading changed")
        data=ctx.read(file)
        readings=data.get("predictions",data)["runs"]["blind"]
        ensure(not (predictions.keys() & readings.keys()),"Duplicate blind reading")
        predictions.update(readings)
    return predictions


def independent_pairs(blind):
    """Project the direct reader's uncorrected fields without looking at prelabels or candidate ids."""
    for r in blind["rules"]:
        for a in r["acts"]:
            if not a["h"]:
                continue
            event=dict(focus=a["h"],kind="后果" if r["m"]=="处罚" else "要求",mode=r["m"],
                       actors=r["s"],conditions=r["cond"],exceptions=[v[0] for v in r["exc"]],
                       recipients=a["to"],materials=a["docs"],times=a["time"])
            yield a["id"],event


def strict_match(text,x,pairs):
    e=deepcopy(x["event"])
    e["conditions"]=[list(q) for q in sorted({tuple(q) for q in e["conditions"]+x["scope"]["outer"]})]
    aligned=[(aid,v) for aid,v in pairs if (v["kind"],v["focus"])==(e["kind"],e["focus"])]
    diff=None
    mode_same=mode_conflict=None
    if len(aligned)==1:
        _,v=aligned[0]
        diff=[k for k in ROLES if sorted(v[k])!=sorted(e[k])]
        mode_same=v["mode"]==e["mode"]
        mode_conflict=modal_issue(text,e,v["mode"])
        state="roles_differ" if diff else "six_roles_equal"
    else:
        state="multiple" if aligned else "no_exact_anchor"
    return dict(state=state,blind_ids=[aid for aid,_ in aligned],role_differences=diff,mode_equal=mode_same,
                modal_disagreement=mode_conflict)


def source_only(c):
    s=c["source"]
    allowed=[q for q in c["links"] if q["ref"] and q["status"]=="pending" and q["authority"]=="context_only"]
    sources={r["ref"]:c["context"][r["ref"]] for r in allowed}
    ensure(all(all(x[k]==s[k] for k in ("doc_version_id","source_id","file_sha256")) for x in sources.values()),
           "Mixed source versions")
    data=dict(unit=s["unit_id"],carrier=s["file_sha256"],title=s["title"],label=s["label"],
              T=s["span"][2],X={k:v["span"][2] for k,v in sources.items()},
              links=[dict(trigger=r["trigger"],ref=r["ref"],kind=r["kind"]) for r in allowed])
    if c.get("reference_regions"):
        data["reference_regions"]=c["reference_regions"]
    return data


def current(c):
    """Expose the current assertion, suppress old opinions, scores, calibration flags, and labels."""
    src=source_only(c)
    foci={x["id"]:x["event"]["focus"] for x in c["cards"]}
    extra=layers.view(c)
    records=[]
    for x in c["cards"]:
        rec={k:deepcopy(x[k]) for k in ("event","bodies","scope","conditional","exceptions","lists",
             "classification","amounts","embedded","object_options","coreference","supplemental","num") if k in x}
        rec["technical_topics"]=x["subjects"]["topics"]
        rec["scope_questions"]=extra.get(x["id"])
        if x.get("parent"):
            rec["delegating_or_parent_action"]=foci[x["parent"]]
        if r:=rec["scope"].get("parent"):
            r["focus"]=foci[r.pop("id")]
        for a,key,b in rec["supplemental"]:
            ensure(key in src["X"] and any(q["ref"]==key and q["trigger"][2]==a[2] for q in src["links"]),
                   "Borrowed context")
            sg.span(src["T"],*a)
            sg.span(src["X"][key],*b)
        records.append(dict(id=fingerprint([src,rec]),claim=rec))
    ensure(len(records)==len({x["id"] for x in records}),"Non-unique review claims")
    form=dict(schema="caac-candidate-review-1",policy=POLICY,source=src,records=records)
    return dict(form_sha256=fingerprint(form),**form)


def blank(form):
    return dict(form_sha256=form["form_sha256"],checks=[
        dict(id=r["id"],verdict="",reason="",evidence=[]) for r in form["records"]],possible_omissions=[])


def spans(obj):
    if isinstance(obj,dict):
        for x in obj.values():
            yield from spans(x)
    elif isinstance(obj,list):
        if len(obj)==3 and type(obj[0]) is int and type(obj[1]) is int and isinstance(obj[2],str):
            yield obj
        else:
            for x in obj:
                yield from spans(x)


def obligations(rec):
    local={k:v for k,v in rec.items() if k not in {"supplemental","scope_questions"}}
    seen={("T",*v) for v in spans(local)}
    for a,k,b in rec["supplemental"]:
        seen.update({("T",*a),(k,*b)})
    return sorted(seen)


def quote(src,proof):
    ensure(type(proof) is list and len(proof)==4,"Expected [source,start,end,quote]")
    key,a,b,v=proof
    ensure(isinstance(key,str) and (key=="T" or key in src["X"]) and isinstance(v,str),
           "Invalid evidence source or type")
    text=src["T"] if key=="T" else src["X"][key]
    span=sg.span(text,a,b,v)
    ensure(references.admits(src.get("reference_regions",{}),key,span),"Outside cited item")
    return [key,*span]


def validate(form,answers):
    """The input form must have been reconstructed from local sealed evidence, never from the reply."""
    ensure(form["form_sha256"]==fingerprint({k:v for k,v in form.items() if k!="form_sha256"}),
           "Changed form")
    ensure(type(answers) is dict and set(answers)=={"form_sha256","checks","possible_omissions"} and
           answers["form_sha256"]==form["form_sha256"],"Mismatched form or envelope")
    index={q["id"]:q["claim"] for q in form["records"]}
    checks=answers["checks"]
    ensure(type(checks) is list and len(checks)==len(index),"Incomplete checks")
    missed=answers["possible_omissions"]
    ensure(type(missed) is list and len(missed)<=64,"Invalid omission list")
    found=[]
    for q in missed:
        evidence=quote(form["source"],q)
        ensure(evidence[0]=="T","Additional claims must come from target text")
        found.append(evidence)
    verdicts={}
    for v in checks:
        ensure(type(v) is dict and set(v)=={"id","verdict","reason","evidence"},"Unknown check fields")
        key,tag=v["id"],v["verdict"]
        ensure(isinstance(key,str) and key in index and key not in verdicts,"Wrong or duplicate claim")
        ensure(isinstance(tag,str) and tag in review.TAGS and isinstance(v["reason"],str)
               and 1<=len(v["reason"].strip())<=1600,"Invalid verdict or reason")
        ensure(type(v["evidence"]) is list and 0<len(v["evidence"])<=128,"Invalid evidence list")
        proof=[quote(form["source"],q) for q in v["evidence"]]
        ensure(len({tuple(z) for z in proof})==len(proof),"Repeated citation")
        claim=index[key]
        needs=obligations(claim) if tag in review.GOOD else [("T",*claim["event"]["focus"])]
        gaps=[[src,a,b,t] for src,a,b,t in needs
              if not any(k==src and p<=a and b<=q for k,p,q,_ in proof)]
        verdicts[key]=dict(tag=tag,coverage_gaps=gaps,evidence=proof,reason=v["reason"],
                           state="insufficient_evidence" if gaps else "opinion_only")
    return dict(form_sha256=form["form_sha256"],checks=verdicts,omissions=found,issued=0,
                independently_signed=False,version_confirmed=False,authority="diagnostic_only")


def build():
    import caac_whole_graph as graph
    source=graph.load()["cases"]
    readings=original()
    ensure(readings.keys()==source.keys(),"Missing blind input")
    cases={}
    counts=Counter()
    changed=matches=0
    for sid,c in source.items():
        form=current(c)
        pairs=list(independent_pairs(readings[sid]))
        rows={}
        for x,r in zip(c["cards"],form["records"],strict=True):
            for span in obligations(r["claim"]):
                quote(form["source"],list(span))
            alignment=strict_match(c["source"]["span"][2],x,pairs)
            counts[alignment["state"]]+=1
            matches+=alignment["state"]=="six_roles_equal" and alignment["mode_equal"]
            changed+=x["triage"]["content_revision"]
            rows[x["id"]]=dict(revised=x["triage"]["content_revision"],candidate_sha256=x["claim_sha"],
                               request_id=r["id"],**alignment)
        cases[sid]=dict(form_sha256=form["form_sha256"],items=rows)
    issues=Counter(v["modal_disagreement"]["status"] for r in cases.values()
                   for v in r["items"].values() if v["modal_disagreement"])
    return dict(archive=graph.ARCHIVE_SHA,cases=cases,counts=dict(counts),modal_issues=dict(issues),revised=changed,
                same_six_and_mode=matches,reviews_of_new_forms=0,authority="diagnostic_only",issued=0)


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--sid",help="Case id, e.g. Q11")
    group=p.add_mutually_exclusive_group()
    group.add_argument("--source",action="store_true",help="Only source text and allowed definitions")
    group.add_argument("--blank",action="store_true",help="Blank review record")
    group.add_argument("--answers",type=Path,help="Local UTF-8 review response")
    a=p.parse_args()
    if a.sid is None:
        ensure(not(a.source or a.blank or a.answers),"Specify a case id")
        report=build()
        sg.save(REPORT,report)
        print(report["counts"],report["same_six_and_mode"],report["revised"])
        return
    import caac_whole_graph as graph
    cases=graph.load()["cases"]
    ensure(a.sid in cases,"Unknown case")
    c=cases[a.sid]
    if a.source:
        result=source_only(c)
    else:
        form=current(c)
        result=blank(form) if a.blank else form
        if a.answers:
            ensure(a.answers.is_file() and a.answers.stat().st_size<=240000,"Not an answer file")
            result=validate(form,strict.parse(a.answers.read_text("utf-8-sig")))
    print(sg.pack(result))


if __name__=="__main__":
    main()
