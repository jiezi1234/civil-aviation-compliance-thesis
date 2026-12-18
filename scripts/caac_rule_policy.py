"""Protected rule-level query. Candidates and scenario simulations have no release power."""
from __future__ import annotations

from contextlib import closing
from datetime import date

import caac_rule_graph as graph
from caac_rule_graph import sg,gate,logic,qty,ensure,pack,fingerprint

# No real approvals have been supplied. The server, not the model, would provision trust.
ISSUED=()
TRUSTED=frozenset()
REVOKED=frozenset()
DECISIONS={"review","verify"}
SOFT={"recipient_exception_review"}


def indivisible(data,key):
    """Alternative acts come as one review and one query result. Neither member can be issued alone."""
    ensure(key in data["rules"],"unknown_rule")
    owners={key}
    frontier=[key]
    while frontier:
        r=data["rules"][frontier.pop()]
        for gid in r["groups"]:
            item=data["groups"][gid]
            if item["axis"]=="actions":
                for peer in item["owners"]:
                    if peer not in owners:
                        owners.add(peer)
                        frontier.append(peer)
    return sorted(owners,key=lambda k:data["rules"][k]["event"]["focus"])


def bundle(data,key):
    keys=indivisible(data,key)
    first=data["rules"][keys[0]]
    source=first["source"]
    rules=[data["rules"][k] for k in keys]
    ensure(all(r["source"]==source for r in rules),"cross_version_group")
    section={}
    for bucket in ("groups","exceptions","quantities"):
        section[bucket]={k:data[bucket][k] for k in sorted({x for r in rules for x in r[bucket]})}
    roots=set(keys)|{source["unit_id"]}|{k for b in section.values() for k in b}
    roots.update(x["target"]["key"] for x in section["quantities"].values())
    while True:
        children={e["dst"] for e in data["edges"] if e["src"] in roots and e["rel"]=="SUBGROUP"}
        if children<=roots:
            break
        roots.update(children)
    # Include the entire clause's unresolved observations. New evidence invalidates prior approvals.
    return dict(version=data["version"],upstream=data["upstream"],source=data["source"],
                keys=keys,rules=rules,**section,scope=data["audit"][source["unit_id"]],
                links=[e for e in data["edges"] if e["src"] in roots and
                       (e["src"]!=source["unit_id"] or e["dst"] in keys)])


def template(b):
    return dict(claim_sha256=fingerprint(b),keys=b["keys"],role=None,status="pending",identity=None,
                version_basis=None,valid_from=None,valid_until=None,notes=None,
                fields={r["id"]:dict(r["review_fields"]) for r in b["rules"]})


def structurally_supported(b):
    main=b["rules"][0]
    e0=main["event"]
    ensure(main["source"]==b["scope"]["source"],"source_mismatch")
    for r in b["rules"]:
        e=r["event"]
        ensure(r["review_status"]=="pending" and not set(r["blocks"])-SOFT and
               not r["upstream_reasons"] and not r["unlocated"] and not r["unattached"],"semantic_hold")
        ensure(e["kind"]=="要求" and e["actors"] and e["modal"] and
               e["modality"] and e["modality"]==gate.MODALS.get(e["modal"][2]) and
               r["canonical"] and r["canonical"]["modality"]==e["modality"],"unstated_obligation")
        ensure(all(e[k]==e0[k] for k in ("actors","modal","modality","conditions","exceptions","times")),
               "group_scope_drift")
        ensure(len(e["exceptions"])==len(r["exceptions"])<=1,"unresolved_exception")
        ensure(not e["times"] or all(any(q["span"][0]<=x[0]<x[1]<=q["span"][1] for q in b["quantities"].values())
                                      for x in e["times"]),"unstructured_time")
        ensure(not r["original_threshold"] or r["quantities"],"missing_threshold")
    groups=list(b["groups"].values())
    actions=[x for x in groups if x["axis"]=="actions"]
    ensure(len(actions)==int(len(b["keys"])>1) and (not actions or actions[0]["owners"]==b["keys"]),
           "missing_peer")
    ensure(not actions or not (b["quantities"] or b["exceptions"] or
           any(x["axis"] not in ("actions","conditions") for x in groups)),"mixed_duty")
    ensure(all(x["axis"] in ("actions","objects","conditions") for x in groups),"unknown_role_operation")
    ensure(all(not q["issues"] and q["kind"]=="comparison" and len(q["limits"])==1 and
               q["limits"][0]["op"] in qty.CODE for q in b["quantities"].values()),"unsupported_measure")
    ensure(len(b["quantities"])<=1 and not (b["quantities"] and e0["modality"]!="must"),
           "quantity_scope_review")
    if e0["modality"]!="must":
        ensure(not any(x["axis"]=="objects" for x in groups),"object_modality_review")
    if len(e0["conditions"])>1:
        for r in b["rules"]:
            triggers=[x for x in groups if r["id"] in x["owners"] and x["axis"]=="conditions"]
            ensure(len(triggers)==1 and [x["span"] for x in logic.leaves(triggers[0]["expr"])]==e0["conditions"],
                   "missing_trigger_group")
    if actions:
        ensure([a["span"] for a in logic.leaves(actions[0]["expr"])]==[r["event"]["focus"] for r in b["rules"]],
               "unbound_action")


def approval(b,receipts,trusted,revoked,day):
    """Two distinct content-bound decisions with the same version basis and active interval."""
    relevant=[x for x in receipts if fingerprint(x) in trusted and set(x["keys"]) & set(b["keys"])]
    if not relevant:
        return "review_missing"
    if any(fingerprint(x) in revoked for x in relevant):
        return "review_revoked"
    if len(relevant)!=2 or {x["role"] for x in relevant}!=DECISIONS:
        return "incomplete_or_conflicting_reviews"
    expected={r["id"]:graph.requirements(r) for r in b["rules"]}
    for x in relevant:
        ensure(x["status"]=="approved" and x["keys"]==b["keys"] and x["claim_sha256"]==fingerprint(b),
               "invalid_or_stale_review")
        ensure(x["fields"]==expected and all(type(x[k]) is str and x[k].strip() for k in
               ("identity","notes","version_basis")), "incomplete_review")
        d=date.fromisoformat(day)
        ensure(date.fromisoformat(x["valid_from"])<=d<date.fromisoformat(x["valid_until"]), "out_of_version")
    ensure(len({x["identity"].strip().casefold() for x in relevant})==2, "same_reviewer")
    ensure(len({(x["valid_from"],x["valid_until"],x["version_basis"]) for x in relevant})==1,
           "version_disagreement")
    structurally_supported(b)
    return "reviewed"


def triggers(b):
    e=b["rules"][0]["event"]
    if not e["conditions"]:
        return None
    if len(e["conditions"])==1:
        return logic.atom(b["scope"]["source"],"conditions",e["conditions"][0])
    matches=[x["expr"] for x in b["groups"].values() if x["axis"]=="conditions"]
    ensure(matches and all(x==matches[0] for x in matches),"conflicting_trigger_trees")
    return matches[0]


def inputs(b):
    result={}
    def addtree(tree):
        if tree:
            for node in logic.leaves(tree):
                result[node["key"]]=node
    addtree(triggers(b))
    for e in b["exceptions"].values():
        addtree(e["exception"])
    for x in b["groups"].values():
        if x["axis"] in ("actions","objects"):
            addtree(x["expr"])
    return result


def assess(b,case):
    """Under reviewed applicability, check bounded components only. Do not assert overall compliance."""
    ensure(type(case) is dict and set(case)<={"scope","facts","measures"},"unknown_case_field")
    if not case.get("scope"):
        return dict(reason="applicability_missing")
    ensure(case["scope"]==fingerprint(b),"case_not_bound_to_rule")
    facts,m=case.get("facts",{}),case.get("measures",{})
    ensure(type(facts) is dict and set(facts)<=set(inputs(b)) and
           all(x is None or type(x) is bool for x in facts.values()),"invalid_boolean")
    ensure(type(m) is dict and set(m)<=set(b["quantities"]),"unknown_measurement")
    def test(t):
        return logic.truth(t,{n["key"]:facts[n["key"]] for n in logic.leaves(t) if n["key"] in facts})
    trigger=triggers(b)
    condition=test(trigger) if trigger else True
    recipient_state={}
    for x in b["exceptions"].values():
        flag=test(x["exception"])
        if x["axis"]=="rule":
            if flag is True or condition is False:
                return dict(reason="rule_not_established")
            if flag is None:
                return dict(reason="exception_missing")
        elif x["axis"]=="recipients":
            for k in ("target","peer"):
                key=x[k]["key"]
                recipient_state[key]=logic.target_applicability(x,key,condition,{x["exception"]["key"]:flag})
        else:
            raise sg.Invalid("unknown_exception")
    if condition is False:
        return dict(reason="rule_not_established")
    if condition is None:
        return dict(reason="conditions_missing")
    if None in recipient_state.values():
        return dict(reason="exception_missing")
    components={}
    for k,q in b["quantities"].items():
        value=m.get(k)
        if value is None:
            return dict(reason="quantity_missing")
        ensure(type(value) is dict and set(value)=={"value","unit"},"invalid_measurement")
        components[k]=qty.compare(q,**value)
    for k,x in b["groups"].items():
        if x["axis"] in ("actions","objects"):
            result=test(x["expr"])
            if result is None:
                return dict(reason="choice_unknown")
            mode=b["rules"][0]["event"]["modality"]
            ensure(mode!="may","permission_not_a_duty")
            components[k]=not result if mode=="must_not" else result
    if None in components.values():
        return dict(reason="quantity_missing")
    return dict(reason="reviewed_rule",components=components,recipients=recipient_state)


def decide(b,receipts,trusted,revoked,day,case):
    """Internal policy function. Trust injection is for offline tests only."""
    try:
        state=approval(b,receipts,trusted,revoked,day)
        if state!="reviewed":
            return dict(reason=state)
        return assess(b,case)
    except (KeyError,IndexError,TypeError,ValueError,OverflowError):
        return dict(reason="verification_failed")


class Protected:
    """Make a validated local snapshot. The externally supplied IDs are lookup keys only."""
    def __init__(self):
        with closing(sg.readonly()) as db:
            self._view=gate.load(db)
            self._data=graph.validate(graph.read(graph.GRAPH),self._view)
        self._seal=fingerprint(self._data)
        self._index=dict(self._view.index)
        self._sources={k:fingerprint(v) for k,v in self._view.source.items()}

    def answer(self,uid,kind,focus,field,*,on=None,case=None):
        ensure(field in graph.ox.FIELDS,"unknown_field")
        row=self._view.source.get(uid)
        if row is None:
            return dict(status="missing",values=None,reason="unknown_source")
        sg.verify_file(row)
        ensure(fingerprint(row)==self._sources[uid] and sg.digest(row["body_text"])==row["body_sha256"],
               "source_mutated")
        key=self._index.get((uid,kind,tuple(focus)))
        base=dict(status="source_only",values=None,citation=sg.cite(row))
        if not key:
            return dict(**base,reason="unknown_action")
        if not ISSUED or not TRUSTED:
            return dict(**base,reason="review_missing")
        ensure(self._seal==fingerprint(self._data),"changed_semantics")
        b=bundle(self._data,key)
        r=self._data["rules"][key]
        ensure(r["source"]["unit_id"]==uid and r["event"]["kind"]==kind and
               pack(r["event"]["focus"])==pack(list(focus)),"query_drift")
        result=decide(b,ISSUED,TRUSTED,REVOKED,on,case)
        if result["reason"]!="reviewed_rule":
            return dict(**base,reason=result["reason"])
        # No flattened value export: the user must see the complete alternative, exception and limits.
        # A failed component is never reinterpreted as compliance with the full regulation.
        return dict(status="reviewed_rule",requested=field,citation=base["citation"],values=None,
                    scope_sha256=fingerprint(b),components=result["components"],
                    recipient_applicability=result["recipients"],rule=b)
