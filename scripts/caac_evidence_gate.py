"""Read a sealed development graph, compile review cards and enforce a separate publication gate."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
import re

import caac_condition_preview as cp
from caac_condition_preview import sg, ox, ensure, read, pack

QUEUE = sg.OUT / "业务核验工作单.json"
GRAPH_SHA = "c73533cfa01f89f4f5d7c4632272a3ff814e35b7b8e7694da7634b88bb6d86aa"
SOURCE_SHA = "adfc0bebb2f5679cbd8d4c70d683549a4e5e29728b06f4bd54f83aba8d850f9a"
# A deployment must explicitly provision trusted digests outside any model output.
# No human adjudications have been supplied for this preview.
TRUSTED_REVIEWS = frozenset()
ISSUED_REVIEWS = ()
MODALS = {"应当": "must", "应": "must", "必须": "must", "不得": "must_not", "禁止": "must_not",
          "不准": "must_not", "严禁": "must_not", "可以": "may"}
ROLES = (*ox.FIELDS, "focus", "modal", "logic", "threshold", "scope", "version", "source", "qualifiers")
NUMBER = re.compile(r"(?:不少于|不超过|至多|至少|不低于|不高于|不得超过)\s*[\d一二三四五六七八九十百千]+")
COMPARE = {"LT":"lt", "GT":"gt", "LE":"lte", "GE":"gte"}
CHOICE = re.compile(r"或者|任选|二者之一|任一项")
QUALIFIED = re.compile(r"至少|至多|通常|方可|原则上")


def qualifier_limits(qualifiers):
    # This evaluator supports Boolean conditions, not alternatives between actions, objects or parties.
    checks = (("unmodeled_choice", CHOICE), ("qualified_scope", QUALIFIED))
    return {name for name, rule in checks if any(rule.search(q) for q in qualifiers)}


def fingerprint(value):
    return sg.digest(pack(value))


def constraints(n, event):
    issues = set()
    if n["source_status"] not in ("multi","direct") or n["remaining"]:
        issues.add("upstream_hold")
    if not event["actors"]:
        issues.add("actor_unknown")
    if event["modality"] is None:
        issues.add("modality_unknown")
    if n["kind"] == "后果":
        issues.add("sanction_scope_review")
    if len(event["times"]) > 1:
        issues.add("time_scope_review")
    if len(event["conditions"]) > 1 and n["logic"] == "unknown":
        issues.add("connector_unknown")
    if event["exceptions"] and len(event["exceptions"]) > 1:
        issues.add("exception_scope_review")
    if n["qualifiers"]:
        issues.add("check_qualifiers")
        issues.update(qualifier_limits(n["qualifiers"]))
    threshold = n["threshold"]
    if threshold:
        if n["action_code"] in COMPARE and COMPARE[n["action_code"]] != threshold.get("operator"):
            issues.add("operator_conflict")
        issues.add("threshold_review")
    elif any(NUMBER.search(s) for s in n["qualifiers"]):
        issues.add("unmodeled_threshold")
    return sorted(issues)


class Preview:
    """Build queryable actions from actual STATES and role edges, excluding quarantined text."""

    def __init__(self, db, graph, *, verify_files=True):
        ensure(graph["snapshot"] == sg.SNAPSHOT and graph["channel"] == "development"
               and graph["review_status"] == "pending" and graph["issued"] == 0, "Unexpected graph state")
        nodes, spans = graph["nodes"], graph["spans"]
        sources, outgoing = {}, defaultdict(list)
        self.source = {}
        self.cards = {}
        self.index = {}
        self.graph = graph
        for key, n in nodes.items():
            ensure(n["review_status"] == "pending", "Mixed trust levels")
            if n["type"] == "ClauseVersion":
                row = sg.get_clause(db,key,verify=verify_files)
                scope = {k:row[k] for k in ("unit_id","doc_version_id","body_sha256","file_sha256")}
                ensure(n["source"]==scope, "Clause source mismatch")
                self.source[key] = row
        for key, x in spans.items():
            row = self.source.get(x["unit_id"])
            ensure(row and x["body_sha256"]==row["body_sha256"] and
                   key==cp.node_id("span",[row["unit_id"],row["body_sha256"],x["span"]]), "Foreign span")
            sg.span(row["body_text"],*x["span"])
        for key, e in graph["edges"].items():
            src, dst, rel, ids, i = (e[k] for k in ("src","dst","rel","evidence","index"))
            ensure(src in nodes and dst in nodes and ids and set(ids)<=set(spans) and
                   e["review_status"]=="pending" and type(i) is int and i>=0, "Invalid edge")
            ensure(key==cp.node_id("edge",[src,rel,dst,ids,i]), "Changed edge")
            if rel == "STATES":
                ensure(src in self.source and nodes[dst]["type"]=="Requirement" and dst not in sources
                       and ids==[nodes[dst]["focus"]] and i==0, "Multiple or invalid source paths")
                sources[dst] = (src,key)
            else:
                ensure(nodes[src]["type"]=="Requirement", "No action on role edge")
                outgoing[src].append((i,key,e))
        ensure(set(sources)=={k for k,n in nodes.items() if n["type"]=="Requirement"}, "Missing STATES")
        isolated = defaultdict(list)
        for issue in graph["quarantined"]:
            ensure(issue["requirement"] in sources, "Orphan failed field")
            isolated[issue["requirement"]].append(issue)
        for key, (uid, path) in sorted(sources.items()):
            n = nodes[key]
            row = self.source[uid]
            ensure(n["source"]==nodes[uid]["source"] and n["kind"] in ox.KINDS, "Scope mismatch")

            def item(ref):
                ensure(ref in spans and spans[ref]["unit_id"]==uid, "Cross-clause join")
                return spans[ref]["span"]

            focus = item(n["focus"])
            ensure(n["action_key"]==ox.action_key(n["source"],n["kind"],focus)
                   and key==cp.node_id("Requirement",n["action_key"]), "Changed action")
            modal = item(n["modal"]) if n["modal"] else None
            event = dict(kind=n["kind"],focus=focus,modal=modal,modality=MODALS.get(modal[2]) if modal else None,
                         logic=n["logic"],cue=item(n["cue"]) if n["cue"] else None,
                         **{k:[] for k in ox.FIELDS})
            evidence = {k:[] for k in ox.FIELDS}
            role_map = {cp.link_type(n["kind"], k):k for k in cp.NODE_TYPES}
            taken = set()
            for i, edge_key, e in sorted(outgoing[key]):
                ensure(e["rel"] in role_map and (e["rel"],i) not in taken, "Invalid role or path order")
                taken.add((e["rel"],i))
                role = role_map[e["rel"]]
                end = nodes[e["dst"]]
                ensure(end["type"]==cp.NODE_TYPES[role] and e["dst"]==cp.node_id(end["type"],end["ref"]),
                       "Wrong target type")
                expected = [n["focus"],end["ref"]]
                if role=="conditions" and n["cue"]:
                    expected.append(n["cue"])
                ensure(e["evidence"]==expected, "Evidence does not identify both endpoints")
                event[role].append(item(end["ref"]))
                evidence[role].append(dict(edge=edge_key, span=end["ref"], path=[path,edge_key]))
            for ref in n["timing"]:
                event["times"].append(item(ref))
                evidence["times"].append(dict(property="timing",span=ref,path=[path]))
            if n["logic"] != "unknown":
                ensure(n["logic"] in ("any","all") and event["cue"] and
                       (cp.ANY if n["logic"]=="any" else cp.ALL).fullmatch(event["cue"][2]) and
                       any(g["members"]==event["conditions"] and g["logic_hint"]==n["logic"] and not g["issues"]
                           for g in ox.lists(row["body_text"])), "Incomplete condition group")
            limits = constraints(n,event)
            if isolated[key]:
                limits.append("unlocated_field")
            card = dict(id=key, sid=n["sid"], source=n["source"], statement=path, event=event,
                        evidence=evidence, threshold=n["threshold"], qualifiers=n["qualifiers"],
                        action_code=n["action_code"], held=isolated[key], issues=limits,
                        state="pending", upstream_reasons=n["remaining"])
            anchor = (uid, n["kind"], tuple(focus))
            ensure(anchor not in self.index, "Indistinguishable actions")
            self.cards[key] = card
            self.index[anchor] = key

    def find(self, uid, kind, focus):
        return self.cards.get(self.index.get((uid,kind,tuple(focus))))


def checklist(card):
    return dict(claim=card, claim_sha256=fingerprint(card), review_status="pending",
                fields={k:"unreviewed" for k in ROLES}, reviewer=None, version_basis=None,
                effective_from=None, effective_until=None, review_notes=None)


def can_consider(card, decision, on):
    """Check an already trusted review. Never perform promotion or issue a receipt here."""
    ensure(decision["claim_sha256"]==fingerprint(card) and decision["claim"]==card, "stale_review")
    ensure(decision["review_status"]=="approved" and
           all(type(decision.get(k)) is str and decision[k].strip() for k in ("reviewer","version_basis","review_notes")),
           "review_incomplete")
    when = date.fromisoformat(on)
    start, end = date.fromisoformat(decision["effective_from"]), date.fromisoformat(decision["effective_until"])
    ensure(start <= when < end, "version_out_of_scope")
    ensure(not set(card["issues"])-{"check_qualifiers"} and not card["held"] and not card["upstream_reasons"],
           "unresolved_risk")
    ensure(set(decision["fields"])==set(ROLES), "incomplete_checklist")
    e = card["event"]
    ensure(e["kind"]=="要求" and e["modality"] in ("must","must_not","may") and e["actors"]
           and e["modal"] and MODALS.get(e["modal"][2])==e["modality"], "unsupported_rule")
    ensure(not card["threshold"] and not any(NUMBER.search(q) for q in card["qualifiers"]), "unsupported_quantity")
    ensure(not qualifier_limits(card["qualifiers"]), "unsupported_qualifier_scope")
    for field, state in decision["fields"].items():
        if field in ox.FIELDS:
            has_value = bool(e[field])
        elif field=="threshold":
            has_value = bool(card["threshold"])
        elif field=="qualifiers":
            has_value = bool(card["qualifiers"])
        elif field=="logic":
            has_value = len(e["conditions"]) > 1
        else:
            has_value = True
        ensure(state == ("verified" if has_value else "verified_absent"), "unknown_field")
    ensure(len(e["exceptions"]) <= 1 and len(e["times"]) <= 1, "complex_scope")
    ensure(len(e["conditions"]) <= 1 or (e["logic"] in ("any","all") and e["cue"]), "unknown_logic")


def outcome(card, facts):
    """Three-valued evaluation over explicit, evidence-keyed facts; no converse inference."""
    e = card["event"]
    yes = [x["span"] for x in card["evidence"]["conditions"]]
    no = [x["span"] for x in card["evidence"]["exceptions"]]
    ensure(len(yes)==len(e["conditions"]) and len(no)==len(e["exceptions"]), "missing_proof")
    ensure(type(facts) is dict and set(facts)<=set(yes+no) and
           all(type(v) is bool or v is None for v in facts.values()), "invalid_case_facts")
    if len(yes)>1:
        ensure(e["logic"] in ("all","any"), "unknown_logic")
    ensure(len(no)<=1, "complex_exceptions")
    values = [facts.get(x) for x in yes]
    if not yes:
        condition = True
    elif e["logic"]=="any":
        condition = True if True in values else None if None in values else False
    else:
        condition = False if False in values else None if None in values else True
    if condition is False or any(facts.get(x) is True for x in no):
        return "rule_not_established"
    if condition is None or any(facts.get(x) is None for x in no):
        return "facts_missing"
    return "supported"


def decide(card, reviews, trusted, on, facts):
    """Internal validator used by negative and synthetic positive tests. Inputs are not a public API."""
    if not card:
        return "unknown_action"
    try:
        matched = [r for r in reviews if fingerprint(r) in trusted and r["claim"]["id"]==card["id"]]
        if not matched:
            return "review_missing"
        if len(matched)!=1:
            return "conflicting_reviews"
        can_consider(card, matched[0], on)
        return outcome(card,facts)
    except (KeyError, TypeError, ValueError, OverflowError):
        return "verification_failed"


def answer(view, uid, kind, focus, field, *, on=None, facts=None, semantic_case=None):
    """Only the deployment's approved review set can open this channel. Never serve a candidate value."""
    ensure(field in ox.FIELDS, "Unsupported field")
    if semantic_case is not None:
        from caac_rule_policy import Protected
        return Protected().answer(uid,kind,focus,field,on=on,case=semantic_case)
    row = view.source.get(uid)
    if row is None:
        return dict(status="missing", values=None, reason="unknown_source")
    sg.verify_file(row)
    ensure(row["body_sha256"]==sg.digest(row["body_text"]), "Source changed")
    card = view.find(uid, kind, focus)
    reason = decide(card, ISSUED_REVIEWS, TRUSTED_REVIEWS, on, {} if facts is None else facts)
    if reason != "supported":
        return dict(status="source_only", values=None, reason=reason, citation=sg.cite(row))
    # A legacy field-level review cannot attest newer alternatives, local exclusions or units.
    return dict(status="source_only", values=None, reason="semantic_review_required", citation=sg.cite(row))


def load(db):
    ensure(sg.file_sha(cp.GRAPH)==GRAPH_SHA and sg.logical_sha(db)==SOURCE_SHA, "Unsealed graph")
    return Preview(db,read(cp.GRAPH))


def worksheet(view):
    cards = [checklist(x) for x in view.cards.values()]
    issues = Counter(z for c in view.cards.values() for z in c["issues"])
    return dict(graph_sha=GRAPH_SHA, source_sha=SOURCE_SHA, human_reviewed=0,
                candidate_count=len(cards), issues=dict(issues), cards=cards)


if __name__ == "__main__":
    with closing(sg.readonly()) as conn:
        data = worksheet(load(conn))
    sg.save(QUEUE,data)
    print(pack({k:v for k,v in data.items() if k!="cards"}))
