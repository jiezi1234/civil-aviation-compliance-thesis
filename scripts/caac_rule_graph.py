"""Compile a versioned semantic extension of the sealed graph. All outputs remain pending."""
from __future__ import annotations

from collections import Counter,defaultdict
from contextlib import closing
import re

import caac_evidence_gate as gate
import caac_rule_logic as logic
import caac_rule_quantity as qty
import caac_rule_measures as measures
from caac_evidence_gate import sg,ox,ensure,read,pack,fingerprint

ROOT=sg.DATA/"rule-semantics-v1"
GRAPH=ROOT/"规则候选图.json"
VERSION="evidence-semantics-1"
CODES=set(qty.CODE.values())
DEFAULTS=re.compile(r"通常|一般(?:不|应|由)|原则上|视情|必要时|如需要|另有规定|方可|除非")
VAGUE=re.compile(r"及时|立即|定期|不定期|第一时间|尽快|迅速|限期")
ROLE_FIELDS=(*ox.FIELDS,"focus","modal","logic","quantities","qualifiers","complements","scope","source","version")
SCOPES={"conditions":"trigger","actions":"performance","objects":"object_choice","actors":"actor_choice",
        "contents":"minimum_contents","materials":"materials","recipients":"recipients"}


def norm_fields(card):
    """Retain the original upstream ID and raw focus separately from the effective comparison."""
    return dict(id=card["id"],upstream_sha256=fingerprint(card),upstream_issues=card["issues"],
                source=card["source"],sid=card["sid"],event=card["event"],statement=card["statement"],
                evidence=card["evidence"],qualifiers=card["qualifiers"],unlocated=card["held"],
                upstream_reasons=card["upstream_reasons"],original_threshold=card["threshold"],
                original_code=card["action_code"],review_status="pending")


def canonical(card,numbers,blocks,resolved):
    """Generate both comparator and code from a single complete raw phrase, never the action verb."""
    e=card["event"]
    codes=[v for v in numbers if v["code"]]
    old=card["threshold"]
    if not codes:
        if old or card["action_code"] in CODES:
            blocks.add("comparator_unresolved")
            return None
        return dict(code=card["action_code"],focus=e["focus"],modality=e["modality"])
    if len(codes)!=1:
        blocks.add("comparator_unresolved")
        return None
    value,=codes
    limit,=value["limits"]
    if old:
        try:
            raw,unit=qty.amount(str(old["value"]),old["unit"])
            ensure((raw,unit,old["operator"])==(limit["value"],limit["unit"],limit["op"]) and
                   old["source_text"]==value["span"][2],"conflicting_quantity")
        except (KeyError,TypeError,ValueError):
            blocks.add("conflicting_quantity")
            return None
    if card["action_code"] in CODES and card["action_code"]!=value["code"]:
        resolved.add("operator_conflict")
    # This is a measured constraint; the negative prefix is already consumed by the comparator.
    # It does not identify the bearer or turn a limit into an independent duty.
    blocks.add("measurement_subject_review")
    return dict(code=value["code"],focus=limit["cue"],operator=limit["op"],quantity=value["id"],
                modality="comparison",source_span=value["span"])


def check_scope(text,card,groups,local,numbers,signals,held,prior):
    e=card["event"]
    i,j,word=e["focus"]
    a,b=logic.sentence(text,e["focus"])
    left,right=logic.sentence(text,e["focus"],comma=True)
    window=logic.cut(text,a,b)
    clause=logic.cut(text,left,right)
    blocks=set(prior)
    resolved=set()
    # A successful representation is not permission to remove independent human review.
    inherited=set(card["issues"])
    mapped={"unmodeled_choice","check_qualifiers","operator_conflict","threshold_review","unmodeled_threshold",
            "time_scope_review","connector_unknown","qualified_scope"}
    blocks.update(inherited-mapped)
    for field,flag in (("actors","actor_unknown"),("modality","modality_unknown")):
        if not e[field]:
            blocks.add(flag)
    if card["held"] or card["upstream_reasons"]:
        blocks.add("upstream_hold")
    if e["kind"]!="要求":
        blocks.add("sanction_scope_review")
    if len(e["actors"])>1:
        blocks.add("multiple_actors_review")
    if any(p[2].startswith(("其","该","前述","上述","本单位")) for p in e["actors"]):
        blocks.add("reference_unresolved")
    if any(p[2] in ("系统","平台","装置","设备") for p in e["actors"]):
        blocks.add("technical_subject_review")
    if word in ("进行","予以","作出","从事","采取","做出"):
        blocks.add("incomplete_predicate")
    if e["modal"]:
        m=e["modal"]
        recent=list(logic.MODALS.finditer(text,a,i))
        if m[0]<a or m[1]>i or recent and list(recent[-1].span())!=m[:2]:
            blocks.add("modal_scope_mismatch")
        if m[0]<left or re.search(r"配合|协调|另由|改由|委托|负责|督促|责令|要求其",text[m[1]:i]):
            blocks.add("shared_subject_review")
    for s in e["times"]:
        if s[0]<a or s[1]>b or (e["modal"] and s[1]<=e["modal"][0] and
                                re.search(r"[，,]",text[s[1]:e["modal"][0]])):
            blocks.add("time_scope_mismatch")
    if DEFAULTS.search(window[2]):
        blocks.add("qualification_review")
    if VAGUE.search(clause[2]):
        blocks.add("uncalibrated_time")
    if "qualified_scope" in inherited:
        blocks.add("qualification_review")
    if len(e["times"])>1:
        blocks.add("multiple_time_roles_review")
    if any(p[0]==i and p[1]==j or p[0]<=i<j<=p[1] for p in e["conditions"]):
        blocks.add("condition_contains_action")
    if any(re.search("根据|依据|按照",s) for s in card["qualifiers"]) or re.search(r"第[零一二三四五六七八九十百\d]+条(?:的)?规定",window[2]):
        blocks.add("external_context_review")
    if re.search(r"(?:下列|以下|如下).{0,15}[：:]$",text[a:b+1]) and not any(
            g["axis"] in ("conditions","contents") for g in groups):
        blocks.add("list_incomplete")
    if any(re.search(r"[或且]|除外|除非",x[2]) for x in e["conditions"]):
        blocks.add("nested_condition_review")
    if len(e["conditions"])>1 and not any(g["axis"]=="conditions" for g in groups):
        blocks.add("condition_scope_unclear")
    if len(local)!=len(e["exceptions"]):
        blocks.add("exception_scope_unclear")
    if any(x["axis"]=="recipients" for x in local):
        blocks.add("recipient_exception_review")
    if "unmodeled_choice" in inherited:
        if any(g["expr"]["op"]=="any" and g["axis"] in ("actions","objects","materials","recipients") for g in groups):
            resolved.add("unmodeled_choice")
        else:
            blocks.add("choice_scope_unclear")
    if any(g["axis"] in ("actors","recipients","materials") for g in groups):
        blocks.add("role_alternative_review")
    if any(g["axis"]=="objects" and re.match(r"负责|承担|组织|履行",text[max(
            p["span"][1] for p in logic.leaves(g["expr"])):]) for g in groups):
        blocks.add("dependent_predicate_review")
    if any(u[0]<v[1] and v[0]<u[1] for u in e["materials"] for v in e["conditions"]+e["exceptions"]):
        blocks.add("material_condition_overlap")
    if word=="遵守" and re.search(r"规定|条例|办法|规则|规章|法律",clause[2]):
        blocks.add("external_context_review")
    covered={tuple(s[:2]) for g in groups for s in connectors(g["expr"])}
    covered.update(tuple(x["cue"][:2]) for x in local)
    # Unmapped connectives are still risks, even if the earlier model omitted every qualifier.
    for sig in signals:
        s=sig["span"]
        if sig["kind"]=="list" or tuple(s[:2]) in covered or (
                sig["kind"]=="heading" and any(start<=s[0]<s[1]<=end for start,end in covered)):
            continue
        if a<=s[0]<b or any(p[0]<=s[0]<p[1] for f in ox.FIELDS for p in e[f]):
            blocks.add("unmapped_connector")
    for g in groups:
        if g["axis"]=="actions" and e["modality"] not in ("must","must_not"):
            blocks.add("permission_scope_review")
    if "unmodeled_threshold" in inherited:
        if numbers and all(any(q["span"][2] in s for q in numbers if q["limits"]) for s in card["qualifiers"]
                           if gate.NUMBER.search(s)):
            resolved.add("unmodeled_threshold")
        else:
            blocks.add("missing_quantity")
    for q in numbers:
        blocks.update(q["issues"])
        if q["binding"]=="trailing_measure" and re.search(r"[、和及与]|以及|并且",text[j:right]):
            blocks.add("shared_measure_scope")
    if held:
        blocks.add("quantity_scope_unresolved")
    if any(s in text[a:b+1] for s in ("下列材料","以下材料")) and re.search("如需要|必要时|除外|或者",text[b:]):
        blocks.add("local_material_scope")
    if e["times"] and not numbers and any(qty.SENSITIVE.search(s[2]) for s in e["times"]):
        blocks.add("missing_quantity")
    if e["modal"] and re.search(r"前提下|若|如需|符合.+的|情况下|发生.+时",text[a:e["modal"][0]]) and not e["conditions"]:
        blocks.add("possible_missing_condition")
    head=canonical(card,numbers,blocks,resolved)
    for risk in ("operator_conflict","threshold_review"):
        if risk in inherited and (not head or not head.get("quantity")):
            blocks.add(risk)
    return window,clause,head,sorted(blocks),sorted(resolved)


def connectors(tree):
    if tree["op"]!="atom":
        yield from tree["cues"]
        for arg in tree["args"]:
            yield from connectors(arg)


def requirements(rule):
    """Values present in a candidate and genuine absence are both subject to review."""
    e=rule["event"]
    values={k:bool(e[k]) for k in ox.FIELDS}
    values.update(focus=True,modal=bool(e["modal"]),logic=bool(rule["groups"] or rule["exceptions"]),
                  quantities=bool(rule["quantities"]),qualifiers=bool(rule["qualifiers"]),
                  complements=bool(rule["complements"]),
                  scope=True,source=True,version=True)
    return {k:("verified" if v else "verified_absent") for k,v in values.items()}


def complements(source,text,card,issues):
    """Preserve a contract counterparty or a responsibility's object without relabeling recipients."""
    e=card["event"]
    i,_,word=e["focus"]
    l,_=logic.sentence(text,e["focus"],comma=True)
    l=max(l,e["modal"][1] if e["modal"] and e["modal"][1]<i else l)
    pattern=None
    if word in ("签订","订立","缔结","签署","协商","会签","商议"):
        pattern=re.compile(r"(?:与|同|和)([^，,；。]{1,36}?)(?:共同|依法|分别)?$")
        kind="counterparty"
    elif word in ("负责","承担责任"):
        pattern=re.compile(r"对([^，,；。]{1,48})$")
        kind="responsibility_scope"
    else:
        return []
    m=pattern.search(text,l,i)
    if not m:
        issues.add("complement_unresolved")
        return []
    if kind=="counterparty" or re.search(r"及|或|、|和|与|等|其|上述",m[1]):
        issues.add("complement_scope_review")
    term=logic.cut(text,*m.span(1))
    return [dict(id=logic.ident("argument",source,card["id"],kind,term),
                 role=kind,span=term,context=logic.cut(text,m.start(),e["focus"][1]))]


def timing_roles(e,numbers):
    rows=[]
    for t in e["times"]:
        hits=[v for v in numbers if t[0]<v["span"][1] and v["span"][0]<t[1]]
        if len(hits)==1:
            v=hits[0]
            role="embedded_frequency" if v["binding"]=="embedded_frequency" else v["kind"]
            if "prohibition_period_review" in v["issues"]:
                role="prohibition_period"
            rows.append(dict(span=t,role=role,quantity=v["id"]))
        elif any(t==c for c in e["conditions"]) and t[2].endswith(("期间","时","期间内")):
            rows.append(dict(span=t,role="applicability"))
        else:
            rows.append(dict(span=t,role="qualitative" if VAGUE.search(t[2]) else "unresolved"))
    return rows


def compile_clause(row,cards):
    """Only source and pending cards enter this function. No labels, sample names or score thresholds."""
    source={k:row[k] for k in ("unit_id","body_sha256","file_sha256","doc_version_id")}
    text=row["body_text"]
    ensure(sg.digest(text)==source["body_sha256"] and cards,"bad_source")
    ensure(len({c["id"] for c in cards})==len(cards),"duplicate_action")
    for c in cards:
        e=c["event"]
        ensure(c["source"]==source and c["state"]=="pending","foreign_action")
        for p in [e["focus"],e["modal"],e["cue"],*(x for f in ox.FIELDS for x in e[f])]:
            if p:
                sg.span(text,*p)
    lists=list(ox.lists(text))
    signals=logic.signals(text,lists)
    groups,exceptions,issues=logic.recognize(source,text,cards,lists)
    numbers,holds=measures.observe(source,text,cards,groups.values())
    hooks=defaultdict(list)
    for g in groups.values():
        for owner in g["owners"]:
            hooks[owner].append(g)
    rules={}
    for card in sorted(cards,key=lambda c:c["id"]):
        k=card["id"]
        gs=sorted(hooks[k],key=lambda g:g["id"])
        local=[x for x in exceptions.values() if x["owner"]==k]
        ns=[x for x in numbers.values() if x["owner"]==k]
        extra=complements(source,text,card,issues[k])
        a,b=logic.sentence(text,card["event"]["focus"])
        hs=[x for x in holds if k in x.get("candidates",[]) or a<=x["span"][0]<b
            or any(p[0]<=x["span"][0]<p[1] for g in gs for p in (y["span"] for y in logic.leaves(g["expr"])))]
        whole,clause,head,blocks,resolved=check_scope(text,card,gs,local,ns,signals,hs,issues[k])
        rules[k]=r=dict(**norm_fields(card),window=whole,clause=clause,canonical=head,
                        timing_roles=timing_roles(card["event"],ns),complements=extra,
                        groups=[x["id"] for x in gs],exceptions=[x["id"] for x in local],
                        quantities=[x["id"] for x in ns],unattached=hs,blocks=blocks,represented=resolved)
        r["review_fields"]={k:"unreviewed" for k in ROLE_FIELDS}
    return dict(rules=rules,groups=groups,exceptions=exceptions,quantities=numbers,
                audit=dict(source=source,signals=signals,held=holds))


def edges(graph):
    """Ordered, proof-bearing links; no projection from an alternative to a standalone obligation."""
    rows=[]
    def add(src,rel,dst,proof,index=0):
        ensure(proof,"edge_without_proof")
        rows.append(dict(src=src,rel=rel,dst=dst,evidence=proof,index=index))
    def attach(k,expr,proof,index=0):
        if expr["op"]=="atom":
            add(k,"MEMBER",expr["key"],[expr["span"],*proof],index)
        else:
            descendant=logic.ident("subtree",k,index,expr)
            add(k,"SUBGROUP",descendant,expr["cues"],index)
            for n,x in enumerate(expr["args"]):
                attach(descendant,x,expr["cues"],n)
    for key,r in graph["rules"].items():
        add(r["source"]["unit_id"],"HAS_CANDIDATE",key,[r["event"]["focus"]])
        for x in r["complements"]:
            add(key,"HAS_COUNTERPARTY" if x["role"]=="counterparty" else "RESPONSIBILITY_SCOPE",
                x["id"],[r["event"]["focus"],x["span"],x["context"]])
    for k,g in graph["groups"].items():
        cue=g["expr"]["cues"]
        for n,owner in enumerate(g["owners"]):
            add(owner,"HAS_GROUP",k,[graph["rules"][owner]["event"]["focus"],*cue],n)
        for n,x in enumerate(g["expr"]["args"]):
            attach(k,x,cue,n)
    for k,x in graph["exceptions"].items():
        local=x["axis"]=="recipients"
        add(x["owner"],"HAS_LOCAL_EXCEPTION" if local else "HAS_RULE_EXCEPTION",k,
            [graph["rules"][x["owner"]]["event"]["focus"],x["scope"]])
        add(k,"WHEN",x["exception"]["key"],[x["exception"]["span"],x["cue"]])
        if local:
            add(k,"EXCLUDES_TARGET",x["target"]["key"],[x["scope"],x["target"]["span"]])
            add(k,"UNAFFECTED_PEER",x["peer"]["key"],[x["scope"],x["peer"]["span"]])
    for k,q in graph["quantities"].items():
        head=graph["rules"][q["owner"]]["event"]["focus"]
        target=q["target"]
        if target["kind"] in ("metric","embedded_action"):
            add(q["owner"],"MEASURES" if target["kind"]=="metric" else "CONTAINS_ACTION",
                target["key"],[head,target["span"]])
        add(target["key"],"HAS_MEASURE",k,[target["span"],q["span"]])
    return sorted(rows,key=lambda v:(v["src"],v["rel"],v["index"],v["dst"]))


def build(view):
    by=defaultdict(list)
    for c in view.cards.values():
        by[c["source"]["unit_id"]].append(c)
    ensure(set(by)==set(view.source),"clause_loss")
    data=dict(version=VERSION,upstream=gate.GRAPH_SHA,source=gate.SOURCE_SHA,channel="development",issued=0,
              rules={},groups={},exceptions={},quantities={},audit={})
    for uid,items in sorted(by.items()):
        result=compile_clause(view.source[uid],sorted(items,key=lambda c:c["id"]))
        data["audit"][uid]=result.pop("audit")
        for bucket,records in result.items():
            ensure(not set(data[bucket]) & set(records),"duplicate_id")
            data[bucket].update(records)
    data["edges"]=edges(data)
    validate_paths(data,view)
    return data


def validate_paths(data,view):
    ensure(set(view.cards)==set(data["rules"]) and data["edges"]==edges(data),"incomplete_graph")
    owned={}
    for key,r in data["rules"].items():
        uid=r["source"]["unit_id"]
        ensure(uid in data["audit"] and r["upstream_sha256"]==fingerprint(view.cards[key]),"unknown_action")
        owned[uid]=owned[key]=uid
        for name in ("groups","quantities","exceptions"):
            for ref in r[name]:
                record=data[name][ref]
                ensure(owned.setdefault(ref,uid)==uid and key in
                       (record["owners"] if name=="groups" else [record["owner"]]),"foreign_scope")
    pending=data["edges"]
    while pending:
        left=[]
        for e in pending:
            if e["src"] not in owned:
                left.append(e)
                continue
            uid=owned[e["src"]]
            ensure(owned.setdefault(e["dst"],uid)==uid,"cross_source_join")
            for p in e["evidence"]:
                sg.span(view.source[uid]["body_text"],*p)
        ensure(len(left)<len(pending),"disconnected_edge")
        pending=left
    ensure(not (set(data["groups"])|set(data["quantities"])|set(data["exceptions"]))-set(owned),"orphan")


def validate(data,view):
    """Recompute from immutable source. A digest supplied by the caller is never a trust anchor."""
    ensure(pack(data)==pack(build(view)), "semantic_mismatch")
    return data


def summary(data):
    rules=list(data["rules"].values())
    return dict(actions=len(rules),units=len(data["audit"]),groups=len(data["groups"]),
                complements=sum(len(r["complements"]) for r in rules),
                by_axis=dict(Counter(g["axis"] for g in data["groups"].values())),
                local_exceptions=sum(x["axis"]=="recipients" for x in data["exceptions"].values()),
                whole_exceptions=sum(x["axis"]=="rule" for x in data["exceptions"].values()),
                quantities=len(data["quantities"]),
                by_type=dict(Counter(q["kind"] for q in data["quantities"].values())),
                held_quantities=sum(len(x["held"]) for x in data["audit"].values()),
                edges=len(data["edges"]),blocks=dict(Counter(b for r in rules for b in r["blocks"])),
                represented=dict(Counter(b for r in rules for b in r["represented"])),
                needs_resolution=sum(bool(r["blocks"]) for r in rules),
                review_candidates=sum(not r["blocks"] for r in rules),approved=0)


def generate():
    with closing(sg.readonly()) as db:
        view=gate.load(db)
        data=build(view)
        validate(data,view)
        sg.save(GRAPH,data)
    return data


if __name__=="__main__":
    print(pack(summary(generate())))
