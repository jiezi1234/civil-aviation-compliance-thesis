"""Working revision after the frozen H test. It never changes the locked engine, labels or first scores.

Use the same preview as caac_clause_pipeline. Recheck each revision on the original text and rebuild
both coverage directions, without applying old votes to a changed predicate.
"""
import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path
import re
import sys

import caac_clause_audit as audit
import caac_clause_coverage as coverage
import caac_clause_inputs as inputs
import caac_clause_links as links
import caac_clause_pipeline as frozen
import caac_clause_resolve as resolve
import caac_clause_roles as roles
from caac_whole_tasks import ctx,sg,ensure

preview=frozen.preview
VERSION="post-H-1"
# A terminal noun must share an unbroken local clause with its marker. A list comma (、) may intervene.
START=re.compile(r"采用|通过|采取|(?<![可给予足得难所加用借因是有])以(?!上|下|后|前|内|来|及|外)|提出")
END=re.compile(r"方式|方法|形式|手段|措施|建议")
CUE=re.compile(r"应当|必须|不得|可以|须要|需要|负责|有权|禁止|无须|无需|不受|免于|分别")
CUT=re.compile(r"[，,。！？；;：:\r\n]")
SEPARATE=re.compile(r"、|或者|以及|或|并且|和|及")
BOUNDARY_WORDS=("要求","责令","督促","委托","通知","提请","指派","责成","决定","申请")


def regions(t):
    """Flag methods and the content of proposals. Never make a proposed disposition effective."""
    intervals=[]
    end=0
    for boundary in [*CUT.finditer(t),None]:
        stop=boundary.start() if boundary else len(t)
        cursor=end
        for noun in END.finditer(t,end,stop):
            openers=list(START.finditer(t,cursor,noun.start()))
            if not openers:
                continue
            start=openers[-1]
            body=t[start.end():noun.start()]
            cursor=noun.end()
            if not (2<=len(body)<=86) or CUE.search(body):
                continue
            if noun[0]=="建议":
                if start[0]!="提出" or not ("等" in body and SEPARATE.search(body)):
                    continue
                role="proposal_content"
                left=start.end()
            elif noun[0]=="措施":
                if start[0] not in ("采取","采用") or not ("等" in body and SEPARATE.search(body)):
                    continue
                role="measure_example"
                left=start.end()
            else:
                if start[0]=="提出" or not t[noun.end():stop].strip():
                    continue
                role="means"
                left=start.start()
            intervals.append(dict(role=role,trigger=sg.span(t,start.start(),start.end(),start[0]),
                       span=sg.span(t,left,noun.start(),t[left:noun.start()]),
                       noun=sg.span(t,noun.start(),noun.end(),noun[0])))
        end=stop+1
    return intervals


def unique_phrase(t,data,raw,unbound):
    """Index a repeated word only when an exact and unique supplied phrase pins it to that same leaf."""
    if unbound["channel"]!="whole" or unbound["code"]!="ambiguous_occurrence":
        return
    read=inputs.reading
    if isinstance(raw,str):
        raw=dict(text=raw,usage={"finish":"stop"})
    if type(raw) is dict and "parts" in raw:
        obj=raw
    else:
        obj=read._payload(raw,[])
    x=deepcopy(obj["acts"][unbound["row"]-1])
    i=unbound["i"]
    ls=data["tree"]["leaves"]
    if x.get("i")!=i:
        return
    leaf=ls[i-1]
    left,right,q=leaf["span"]
    word,phrase=x.get("h"),x.get("b")
    if not (isinstance(word,str) and word.strip() and isinstance(phrase,str) and len(phrase)>len(word)
            and not CUT.search(phrase) and q.count(phrase)==t.count(phrase)==1 and phrase.count(word)==1):
        return
    positions=[m.start() for m in re.finditer(r"(?="+re.escape(word)+")",q)]
    inside=[p for p in positions if q.index(phrase)<=p and p+len(word)<=q.index(phrase)+len(phrase)]
    if len(inside)!=1 or len(positions)<2:
        return
    x["h"]=[word,positions.index(inside[0])+1]
    read._adapt(t,ls,x,{i},[])
    try:
        act=inputs.schema.action(t,ls,x)
        read._polarity(t,ls,act)
    except sg.Invalid:
        return
    act["row"]=unbound["row"]
    if act["body"][2]!=phrase or act["original"][0]!=left+inside[0] or act["original"][1]>right:
        return
    unit=data["readings"]["whole"]["units"][i-1]
    if not audit.operative(unit):
        return
    r=resolve.candidate(t,data["tree"],leaf,data["attributes"][str(i)],"whole",unit,act)
    if r["disposition"]=="excluded" or "possible_composite" in r["issues"]:
        return
    return r


def within(h,span):
    return span[0]<=h[0]<h[1]<=span[1]


def full_predicate(r,others):
    # If the supplied object starts after the whole predicate, it cannot justify removing its suffix.
    a,b,q=r["original"]
    h=r["event"]["focus"]
    if (h[0]!=a or h[1]>=b or len(q)!=4 or len(h[2])!=2 or h[2] in BOUNDARY_WORDS
            or audit.MODAL_ONLY.fullmatch(h[2]) or re.match(r"应当|不得|必须|可以|无须|无需",q)):
        return False
    args=r["event"]["materials"]+r["event"]["recipients"]
    return (any(v[0]==b and within(v,r["body"]) for v in args)
            and not any(within(v,r["original"]) for v in args)
            and not any(z is not r and within(z["event"]["focus"],r["original"]) for z in others))


def amend(t,data,raw):
    picked,rows,rejected,units=resolve.choose(t,data,list(data["readings"]))
    by_ref={r["ref"]:r for r in rows}
    zones=regions(t)
    edits=[]

    def match(h):
        return next((z for z in zones if within(h,z["span"])),None)

    def log(r,code,evidence,**details):
        edits.append(dict(ref=r["ref"],i=r["i"],code=code,evidence=evidence,**details))

    def admit(r,why):
        if any(resolve.conflict_head(x,r) for x in picked) or match(r["event"]["focus"]):
            return False
        peers=[x for x in rows if x is not r and x["channel"]!="rule"
               and resolve.signature(x)==resolve.signature(r)
               and (x["disposition"]=="held" or x["reason"]=="listed_method")]
        r.update(disposition="selected",reason=why,support=[r["ref"]]+[v["ref"]for v in peers])
        r["issues"]=sorted(set(r["issues"])|{"post_test_recheck","check_roles_after_change"})
        if not any(z["channel"]=="blind" for z in peers):
            r["issues"].append("no_cross_provider_match")
        for peer in peers:
            peer.update(disposition="aligned",reason="same_anchor",selected=r["ref"])
        picked.append(r)
        return True

    for r in list(picked):
        covered=match(r["event"]["focus"])
        if covered:
            for ref in r["support"]:
                by_ref[ref].update(disposition="excluded",reason=covered["role"])
            picked.remove(r)
            log(r,covered["role"],covered["span"],noun=covered["noun"])
        elif full_predicate(r,picked):
            prior=r["event"]["focus"]
            r["event"]["focus"]=r["original"]
            r["issues"]+=["check_roles_after_change","post_test_recheck","check_compound_boundary"]
            r["repairs"].append("preserve_proposed_predicate")
            for ref in r["support"][1:]:
                by_ref[ref].update(disposition="held",reason="different_proposed_boundary")
            r["support"]=[r["ref"]]
            log(r,"preserve_proposed_predicate",r["body"],before=prior,after=r["original"])

    for r in rows:
        if r["channel"]!="whole" or r["reason"]!="listed_method" or r["disposition"]!="excluded":
            continue
        unit=units[r["i"]]
        attr=data["attributes"][str(r["i"])]
        supported=any(audit.operative(u) for u in unit.values())
        if not supported:
            continue
        if not (audit.operative(unit["whole"]) or attr["cue"] or
                any(x["channel"]=="blind" and resolve.signature(x)==resolve.signature(r) for x in rows)):
            continue
        if admit(r,"local_method_boundary"):
            log(r,"local_method_boundary",r["body"])
    for failed in list(rejected):
        recovered=unique_phrase(t,data,raw,failed)
        if recovered and admit(recovered,"unique_phrase_anchor"):
            rows.append(recovered)
            rejected.remove(failed)
            log(recovered,"unique_phrase_anchor",recovered["body"],after=recovered["event"]["focus"])

    # A rule-derived child cannot outlive the very predicate that justified its creation.
    live={r["ref"] for r in picked}
    for r in list(picked):
        parents=r.get("derived_from",[])
        if (r.get("parent_ref") and r["parent_ref"] not in live) or (
              parents and all(by_ref[ref]["disposition"]=="excluded" for ref in parents)):
            r.update(disposition="held",reason="parent_withdrawn")
            picked.remove(r)
            log(r,"parent_withdrawn",r["body"])
    picked.sort(key=resolve.signature)
    return picked,rows,rejected,units,zones,edits


def regenerate(data,t,picked,rows,invalid,units):
    """Reissue draft identities, not approvals. The unmodified reading audit remains available."""
    sid=data["sample_id"]
    channels=list(data["readings"])
    case=data["case"]
    report=data["coverage"]
    cards=[coverage.make_card(case["source"],sid,r) for r in picked]
    for c in cards:
        roles.apply(t,c)
    links.parent_links(cards)
    groups=links.action_groups(t,cards,data["structure"])
    lists=links.list_links(t,data["structure"],cards,data["attributes"])
    case.update(cards=cards,groups=groups,lists=lists)
    forward=coverage._forward(data,units,cards,lists,rows,invalid,channels)
    reverse=coverage._claims(t,case["source"],cards,data["tree"])
    for c in cards:
        entry=forward[c["i"]-1]
        if entry["state"]!="action":
            links.tag(c,"fragment_review")
        if entry["questions"] and "local" not in channels:
            links.tag(c,"local_read_pending")
        c["triage"]=coverage.gate.triage(case,c)
        c["claim_sha"]=sg.digest(sg.pack(c))
    anchored={ref:c["id"]for c in cards for ref in c["support"]}
    decisions=[]
    for r in rows:
        decisions.append(dict(channel=r["channel"],row=r["row"],i=r["i"],ref=r["ref"],
              proposed=r["original"],focus=r["event"]["focus"],body=r["body"],kind=r["event"]["kind"],
              disposition=r["disposition"],reason=r["reason"],card=anchored.get(r["ref"]),
              issues=sorted(set(r["issues"])),repairs=r["repairs"],
              derived_from=r.get("derived_from",[r["parent_ref"]] if "parent_ref" in r else [])))
    decisions.extend(dict(**r,card=None) for r in invalid)
    states=Counter(r["state"] for r in forward)
    report.update(forward=forward,reverse=reverse,decisions=decisions,
                  empty="contains_candidates" if cards else "unresolved",
                  counts={k:states[k] for k in coverage.STATES},
                  decision_counts=dict(Counter(r["disposition"] for r in decisions)))
    coverage.check(t,data,case,report,channels)


def infer(c,sid,whole,blind=None,local=None):
    data=frozen.infer(c,sid,whole,blind,local)
    origin=sg.digest(sg.pack(data))
    t=c["T"]["span"][2]
    picks,rows,refused,units,zones,changes=amend(t,data,whole)
    if changes:
        regenerate(data,t,picks,rows,refused,units)
    data["frozen_stages"]=data.pop("stages")
    data["revision"]=dict(version=VERSION,frozen_sha256=origin,edits=changes,nominal_regions=zones,
                          status="development_only",prior_approvals_reused=False)
    return data


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    group=ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--packet",type=Path)
    group.add_argument("--unit")
    ap.add_argument("--sid",required=True)
    for k in ("whole","blind","local","output"):
        ap.add_argument("--"+k,type=Path)
    args=ap.parse_args()
    obj=frozen.old.packet(args.unit) if args.unit else ctx.read(args.packet)
    c=obj if "T" in obj else obj[args.sid]
    if args.whole:
        raw=[frozen.load_response(getattr(args,k),k,args.sid) for k in ("whole","blind","local")]
        d=infer(c,args.sid,*raw)
    else:
        ensure(not args.blind and not args.local,"Missing primary read")
        d=preview(c,args.sid)
    if args.output:
        ctx.freeze(args.output,d)
        print(sg.file_sha(args.output),"issued",d["issued"])
    else:
        sys.stdout.write(sg.pack(d)+"\n")


if __name__=="__main__":
    main()
