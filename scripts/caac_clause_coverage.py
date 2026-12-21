"""Account for every piece, every proposed predicate, and every accepted draft in both directions."""
from collections import Counter, defaultdict
from copy import deepcopy
from caac_whole_tasks import sg, ensure
import caac_whole_gate as gate
import caac_clause_audit as audit
import caac_clause_links as links
import caac_clause_resolve as resolve
import caac_clause_roles as roles

STATES=("action","linked","explained","conflict","pending")


def make_card(src,sid,r):
    event=deepcopy(r["event"])
    key=[src["unit_id"],src["file_sha256"],src["body_sha256"],event["focus"],event["kind"]]
    card=dict(id=sid+"/"+sg.digest(sg.pack(key))[:20],piece=r["i"],i=r["i"],event=event,
              channel=r["channel"],origin=r["ref"],support=list(r["support"]),
              bodies=[r["body"]],proposed=r["original"],parent_hint=r["parent"],
              group_hint=r["group"],polarity=r["polarity"],exemption=r["exemption"],
              handling=r["reason"],subjects={"topics":[]},conditional=bool(event["conditions"]),
              review=dict(group_votes={},act_votes={}),repairs=sorted(set(r["repairs"])),
              barriers=sorted(set(r["issues"])),version_approval=False,human_approval=False,
              status="needs_review")
    if r["exemption"]:
        links.tag(card,"exemption_not_prohibition")
    return card


def _claims(t,src,cards,index):
    evidence=[]
    for c in cards:
        e=c["event"]
        h=sg.span(t,*e["focus"])
        x=index["leaves"][c["i"]-1]
        ensure(x["span"][0]<=h[0]<h[1]<=x["span"][1],"Predicate not in its fragment")
        ensure(c["bodies"] and all(b[0]<=h[0]<h[1]<=b[1] for b in c["bodies"]),"Detached phrase")
        for b in c["bodies"]+[c["proposed"]]:
            sg.span(t,*b)
        if e["cue"]:
            sg.span(t,*e["cue"])
        for field in resolve.ROLES:
            for arg in e[field]:
                sg.span(t,*arg)
        ensure(not c["exemption"] or e["mode"] not in ("禁","应"),"Exemption overwritten")
        if c["parent"]:
            ensure(c["parent"]!=c["id"] and any(y["id"]==c["parent"] for y in cards),"Detached parent")
        evidence.append(dict(card=c["id"],i=c["i"],node=x["node"],unit_id=src["unit_id"],
                             body_sha256=src["body_sha256"],focus=h,body=c["bodies"][0],
                             kind=e["kind"],proposed=c["proposed"],support=c["support"],
                             parent=c["parent"],group=c["group_id"],accepted_as_fact=False))
    return evidence


def _forward(data,units,cards,lists,rows,invalid,channels):
    direct=defaultdict(list)
    linked=defaultdict(set)
    targets=defaultdict(set)
    details=defaultdict(set)
    origins=defaultdict(list)
    rejected=defaultdict(list)
    for card in cards:
        direct[card["i"]].append(card["id"])
    for row in rows:
        origins[row["i"]].append(row["ref"])
        if row["disposition"]=="held":
            details[row["i"]].add("unresolved_candidate")
    for r in invalid:
        rejected[r["i"]].append(r["ref"])
        if r["i"]:
            details[r["i"]].add("unanchored_proposal")
    for i,by in units.items():
        for k,u in by.items():
            for j in u["targets"]:
                if j!=i:
                    targets[i].add(j)
                    linked[i].update(direct[j])
                    # Links here are evidence for review only. They never create a role edge.
                    if direct[i] and not direct[j] and any(
                            i in w["targets"] for w in units[j].values()):
                        linked[j].update(direct[i])
    for group in lists:
        for item in group["members"]:
            for i in item["fragments"]:
                if group["attached"]:
                    linked[i].add(group["attached"])
                elif group["reason"] and not item["actions"]:
                    details[i].add(group["reason"])
    for k in channels:
        for e in data["readings"][k]["issues"]:
            if e["i"] and e["code"] in ("duplicate_fragment","duplicate_predicate","bad_targets",
                                        "bad_reason","unaccounted_fragment","undecided"):
                details[e["i"]].add(e["code"])
    records=[]
    scope={q["i"]:q["reasons"] for q in data["recheck"]}
    for leaf in data["tree"]["leaves"]:
        i=leaf["i"]
        by=units[i]
        reasons=details[i]
        known={k:u for k,u in by.items() if u["quote"] and "未定" not in u["uses"]}
        active={k for k,u in known.items() if audit.operative(u)}
        use=set(v for u in known.values() for v in u["uses"])
        if len(known)<len(by):
            reasons.add("missing_reading")
        if active and len(active)<len(known):
            reasons.add("semantic_disagreement")
        if direct[i] and not active:
            reasons.add("no_action_label")
        if active and not direct[i]:
            reasons.add("uncovered_action_label")
        if "后果" in use and direct[i] and not any(
                c["event"]["kind"]=="后果" for c in cards if c["i"]==i):
            reasons.add("consequence_conflict")
        if targets[i] and not linked[i] and not direct[i]:
            reasons.add("unresolved_target")
        if len(linked[i])>1:
            reasons.add("multiple_possible_targets")
        if not direct[i] and not linked[i] and use & audit.schema.LINKED and not use & audit.PURE:
            reasons.add("no_role_target")
        if not direct[i] and not linked[i] and data["attributes"][str(i)]["cue"]:
            reasons.add("unexplained_cue")
        if not known:
            state="pending"
        elif reasons & {"unresolved_candidate","semantic_disagreement","no_action_label",
                         "consequence_conflict","uncovered_action_label","duplicate_predicate"}:
            state="conflict"
        elif reasons:
            state="pending"
        elif direct[i]:
            state="action"
        elif linked[i]:
            state="linked"
        elif known and use & audit.PURE and not active:
            state="explained"
        else:
            reasons.add("no_explanation")
            state="pending"
        records.append(dict(i=i,node=leaf["node"],span=leaf["span"],items=leaf["items"],
            state=state,actions=direct[i],linked=sorted(linked[i]),proposals=origins[i],
            rejected=rejected[i],questions=scope.get(i,[]),targets=sorted(targets[i]),
            limitations=sorted(reasons),readings={k:{z:u[z] for z in ("uses","quote","targets")}
                                               for k,u in by.items()}))
    return records


def process(src,sid,data,channels):
    t=src["span"][2]
    chosen,rows,invalid,units=resolve.choose(t,data,channels)
    cards=[make_card(src,sid,r) for r in chosen]
    for card in cards:
        roles.apply(t,card)
    links.parent_links(cards)
    groups=links.action_groups(t,cards,data["structure"])
    lists=links.list_links(t,data["structure"],cards,data["attributes"])
    reverse=_claims(t,src,cards,data["tree"])
    forward=_forward(data,units,cards,lists,rows,invalid,channels)
    tally=Counter(r["state"] for r in forward)
    unlocalized=[dict(channel=k,**e) for k in channels for e in data["readings"][k]["issues"] if e["i"] is None]
    warnings=sorted({a[0] for a in data["tree"]["issues"]}|{x["code"] for x in unlocalized})
    if src.get("review_status")!="approved":
        warnings.append("source_version_review")
    if any(not data["readings"][k]["request_bound"] for k in channels):
        warnings.append("offline_unbound_response")
    if len(channels)==1:
        warnings.append("missing_independent_read")
    case=dict(source=src,source_warnings=warnings,released=False,reported_status="source_only",
              cards=cards,groups=groups,lists=lists,authority="draft_only",issued=0)
    for card in cards:
        report=forward[card["i"]-1]
        if report["state"]!="action":
            links.tag(card,"fragment_review")
        if report["questions"] and "local" not in channels:
            links.tag(card,"local_read_pending")
        card["triage"]=gate.triage(case,card)
        card["claim_sha"]=sg.digest(sg.pack(card))
    # All proposals must have exactly one trace, including rejected and rule-derived ones.
    decisions=[]
    anchored={ref:c["id"] for c in cards for ref in c["support"]}
    for r in rows:
        h=r["event"]["focus"]
        decisions.append(dict(channel=r["channel"],row=r["row"],i=r["i"],ref=r["ref"],
                              proposed=r["original"],focus=h,body=r["body"],kind=r["event"]["kind"],
                              disposition=r["disposition"],reason=r["reason"],card=anchored.get(r["ref"]),
                              issues=sorted(set(r["issues"])),repairs=r["repairs"],
                              derived_from=r.get("derived_from",[r["parent_ref"]] if "parent_ref" in r else [])))
    for r in invalid:
        decisions.append(dict(**r,card=None))
    normal=not (cards or unlocalized or tally["conflict"] or tally["pending"] or invalid)
    empty="contains_candidates" if cards else ("explicit_empty" if normal and "blind" in channels else "unresolved")
    coverage=dict(forward=forward,reverse=reverse,decisions=decisions,global_issues=unlocalized,
        empty=empty,counts={k:tally[k] for k in STATES},decision_counts=dict(Counter(x["disposition"] for x in decisions)))
    check(t,data,case,coverage,channels)
    return case,coverage


def check(t,data,case,cov,channels):
    index=data["tree"]
    audit.schema.tree.verify(t,index)
    f,r,d=cov["forward"],cov["reverse"],cov["decisions"]
    ensure([x["span"] for x in f]==[x["span"] for x in index["leaves"]] and
           [x["i"] for x in f]==list(range(1,len(f)+1)) and len(f)==sum(cov["counts"].values()),
           "Fragment coverage changed")
    ensure("".join(x["span"][2] for x in f)==t,"Incomplete source")
    ensure(len({x["ref"] for x in d})==len(d),"Duplicate decision")
    for k in channels:
        count=data["readings"][k]["raw_count"] or 0
        ensure(sorted(x["row"] for x in d if x["channel"]==k)==list(range(1,count+1)),"Untraced reply row")
    cards=case["cards"]
    ids={c["id"] for c in cards}
    ensure(r==_claims(t,case["source"],cards,index) and len(ids)==len(cards),"Reverse coverage changed")
    ensure(Counter(y for x in f for y in x["actions"])==Counter(ids),"Broken forward references")
    ensure(all(set(x["linked"])<=ids for x in f),"Broken link")
    ensure(all((x["card"] in ids)==(x["disposition"] in ("selected","aligned")) for x in d),
           "Proposal outcome drift")
    for c in cards:
        ensure(c["claim_sha"]==sg.digest(sg.pack({k:v for k,v in c.items() if k!="claim_sha"})) and
               c["id"] in f[c["i"]-1]["actions"],"Card or position changed")
    gate.block_release(dict(authority="draft_only",issued=0,cases={"unit":case}))
