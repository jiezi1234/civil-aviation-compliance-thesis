"""Synthesize reviewable action candidates without consulting any reference or diagnostic answer."""
from collections import Counter, defaultdict
import re

import caac_rule_logic as logic
import caac_rule_measures as measures
import caac_whole_align as align
import caac_whole_decode as dec
import caac_whole_review as reviews
import caac_whole_scope as scope
from caac_whole_align import unique
from caac_whole_tasks import ctx, ensure, sg, ROOT

OUT = ROOT / "整条规则候选.json"
GROUP = re.compile(r"(至少(?:明确|包括|载明)|提交|符合|满足|具备)(?:如下|下列|以下)(内容|材料|条件|要求)")
GROUP_KIND = {"内容": "minimum_contents", "材料": "submission_list", "条件": "eligibility", "要求": "requirements"}
OPTIONAL = re.compile(r"[(（](如(?:有)?需要|必要时|如适用|如有|适用时)[)）]")
REFERENCED = re.compile(r"《[^》]+》|(?:参见|详见|见)附件[零一二三四五六七八九十0-9０-９]+")
MANDATE = re.compile(r"不得|禁止|不准|必须|应当|方可|可以|应(?![急答对])")
CONDITION_PREFIX = re.compile(r"^第[^\s条]{1,16}\s*条\s*")
NEG = {"不得", "不准", "禁止"}
PART = {"m": "mode", "s": "actors", "cond": "conditions", "exc": "exceptions",
        "time": "times", "docs": "materials", "to": "recipients"}


def pick(xs):
    return xs[0] if xs else None


def enumeration(t, c, h):
    out = []
    for g in c["groups"]:
        first = g["members"][0]
        if h[1] > first[0] or g["issues"] or not logic.numbered_boundaries(t, g["members"]):
            continue
        a = dec.around(t, h)[0]
        matches = [m for m in GROUP.finditer(t, a, first[0]) if m.start() <= h[0] < m.end()
                   and re.fullmatch(r"\s*[：:]\s*[（(](?:一|1|１|a|A)[)）]\s*", t[m.end():first[0]])]
        if len(matches) == 1:
            m = matches[0]
            members = g["members"]
            qualifiers = []
            for member in members:
                for v in OPTIONAL.finditer(t, member[0], member[1]):
                    left = max(t.rfind(sep, member[0], v.start()) for sep in "，,；;")
                    start = left + 1 if left >= member[0] else member[0]
                    if start < v.start():
                        qualifiers.append(dict(test=ctx.span(t, v, 1), member=member,
                                               target=sg.span(t, start, v.start(), t[start:v.start()]),
                                               state="local_candidate"))
            out.append(dict(kind=GROUP_KIND[m[2]], cue=ctx.span(t, m), members=members, local=qualifiers,
                            logic="minimum" if m[1].startswith("至少") else "enumerated"))
    return out


def role_sets(candidate):
    current = candidate["current"]
    base = {}
    if candidate["prior"]:
        base = {role: unique(q for p in candidate["prior"] for q in p["event"][role])
                for role in align.ROLES.values()}
    fresh = {}
    for field, role in align.ROLES.items():
        values = []
        for r, a, _ in current:
            if field == "exc":
                values.extend(v[0] for v in r["exc"] if (a["b"] and dec.contains(a["b"], v[1]))
                              or any(dec.overlaps(v[1], w) for w in a["time"] + a["to"] + a["docs"]))
            else:
                values.extend((r if field in r else a)[field])
        fresh[role] = unique(values)
    return base, fresh


def core(c, candidate, base, fresh):
    t = c["T"]["span"][2]
    h, links = candidate["focus"], candidate["current"]
    old = candidate["prior"]
    modes = sorted({r["m"] for r, _, _ in links})
    mode = pick(modes) or (align.MODE.get(old[0]["event"]["modality"], "未知") if old else "未知")
    event = dict(focus=h, kind="要求", mode=mode, cue=None, action_logic="单", condition_logic="未知")
    repairs, flags = set(), set()
    for field in align.ROLES.values():
        event[field] = fresh[field] or base.get(field, [])
        if not fresh[field] and base.get(field):
            repairs.add("retained_" + field)
    if len(modes) > 1 or candidate["variant_conflict"]:
        flags.add("separate_rule_variants")
        if candidate["variant_conflict"]:
            # Leave disputed slots empty. Original groups remain visible for side-by-side adjudication.
            for f, role in align.ROLES.items():
                variants = {sg.pack((r if f in r else a)[f]) for r, a, _ in links}
                if len(variants) > 1:
                    event[role] = []
    if mode == "处罚" or any(p["event"]["kind"] == "后果" for p in old):
        event["kind"] = "后果"
    if scope.PUNITIVE.search(h[2]) and (old or re.search(r"罚款|责令|警告|吊销|撤销", dec.around(t, h)[2])):
        if event["kind"] != "后果" or mode != "处罚":
            repairs.add("consequence_category")
        event["kind"] = "后果"
        if mode != "处罚":
            flags.add("consequence_mode_review")
    if links:
        r, a, why = links[0]
        event["action_logic"], event["condition_logic"] = r["op"], r["join"]
        event["cue"] = r["cue"]
        if why != "literal":
            repairs.add(why)
        if len(r["acts"]) > 1 and r["op"] == "单":
            flags.add("action_logic_incomplete")
        if len(r["acts"]) == 1 and r["op"] not in ("单", "未知"):
            flags.add("dangling_action_group")
        if r["op"] in ("或", "复合"):
            flags.add("joint_scope_required")
        if len(r["cond"]) > 1 and r["join"] in ("单", "未知"):
            flags.add("condition_logic_unknown")
    if not event["cue"] and old:
        event["cue"] = old[0]["event"]["modal"]
    if event["cue"] and mode in {"禁", "应", "可"}:
        q = event["cue"][2]
        explicit = "禁" if q in NEG else "可" if q in {"方可", "可以"} else "应" if q in {"应", "应当", "必须"} else None
        if explicit and explicit != mode:
            flags.add("modality_conflict")
    if mode == "未知":
        flags.add("unknown_mode")
    if not links:
        flags.add("absent_from_whole")
    if len(old) > 1:
        repairs.add("deduplicated_overlap")
    if g := candidate["group"]:
        event["conditions"] = g["members"]
        event["condition_logic"] = "或" if g["op"] == "any" else "且"
        if len(links) > 1:
            repairs.add("condition_branches_rejoined")
        if g["outer"]:
            repairs.add("outer_scope_separate")
        if g["covered_members"] < len(g["members"]):
            flags.add("condition_reconstruction")
    return event, repairs, flags


def adjust_roles(c, candidate, event, flags, repairs):
    """Keep time in its own syntactic scope. Material and condition collections are distinct."""
    t, h = c["T"]["span"][2], candidate["focus"]
    lists = enumeration(t, c, h)
    relations = []
    for g in lists:
        if g["kind"] == "submission_list":
            event["materials"] = g["members"]
            if g["local"]:
                repairs.add("conditional_material")
                flags.add("local_material_scope")
        elif g["kind"] == "eligibility":
            event["conditions"] = g["members"]
            event["condition_logic"] = "列项待核"
            repairs.add("eligibility_group")
            flags.add("nested_conditions")
        elif g["kind"] == "minimum_contents":
            # Preserve contents as the contract's required content, not independently submitted files.
            event["materials"] = unique(x for x in event["materials"] if not any(
                dec.contains(y, x) for y in g["members"]))
            repairs.add("minimum_contents")
    for role in ("times", "recipients", "materials"):
        keep = []
        for v in event[role]:
            if role == "times" and any(dec.contains(x, v) and not dec.contains(x, h) for x in event["conditions"]):
                relations.append(dict(type="condition_time", mention=v))
                repairs.add("time_inside_condition")
            elif role in ("recipients", "times") and re.match(r"(?:每年)?组织的", t[v[1]:]):
                relations.append(dict(type="embedded_organizer" if role == "recipients" else "organization_frequency",
                                      mention=v))
                repairs.add("embedded_event")
            elif role == "times" and re.fullmatch(r"(?:逾期|未|迟).*(?:改正|报送|报告)", v[2]):
                relations.append(dict(type="condition_not_deadline", mention=v))
                repairs.add("time_inside_condition")
            elif role == "materials" and any(dec.contains(m, v) for g in lists for m in g["members"]
                                             if g["kind"] == "minimum_contents"):
                continue
            else:
                keep.append(v)
        event[role] = keep
    return lists, relations


def exception_scope(c, k, event, flags, repairs):
    t, h = c["T"]["span"][2], event["focus"]
    # A paired parenthesis around an exception can be recovered from T. Never apply it to all recipients.
    clause = dec.around(t, h)
    candidates = [ctx.span(t, m, 1) for m in re.finditer(r"[(（]([^()（）\n]{1,50}除外)[)）]", t)
                  if clause[0] <= m.start() and m.end() <= clause[1]]
    for ex in candidates:
        if any(v[1] == ex[0]-1 for v in event["recipients"]) and h[1] < ex[0]:
            event["exceptions"] = unique(event["exceptions"] + [ex])
    card = dict(id=k, event=event)
    local = logic.local_exceptions(align.source(c), t, card)
    found = []
    for x in local:
        found.append(dict(type="recipient", target=x["target"]["span"], untouched=x["peer"]["span"],
                          scope=x["scope"], cue=x["cue"], exception=x["exception"]["span"]))
        repairs.add("local_exception_binding")
    for ex in event["exceptions"]:
        if any(dec.contains(x["scope"], ex) for x in found):
            continue
        if len(event["times"]) == 1 and ex in candidates and dec.contains(clause, ex) and dec.contains(
                clause, event["times"][0]) and 0 <= ex[0]-max(event["times"][0][1], h[1]) <= 14:
            found.append(dict(type="time_candidate", exception=ex, target=event["times"][0]))
            flags.add("calendar_basis")
        else:
            flags.add("exception_scope_unresolved")
    return found


def amounts(c, cards):
    t = c["T"]["span"][2]
    observations, held = measures.discover(t)
    for obs in observations:
        bound, route = [], None
        v = obs["span"]
        # A condition quantity never becomes an action deadline.
        for card in cards:
            if any(dec.contains(x, v) for x in card["event"]["conditions"]):
                bound.append(card)
        if bound:
            route = "condition"
        else:
            bound = [x for x in cards if dec.overlaps(x["event"]["focus"], v)
                     or any(dec.contains(b, v) for b in x["bodies"])]
            route = "body"
        if not bound:
            bound = [x for x in cards if any(dec.overlaps(p, v) for p in x["event"]["times"] + x["num"])
                     and dec.contains(dec.around(t, x["event"]["focus"]), v)]
            route = "explicit"
        if not bound:
            bound = [x for x in cards if dec.contains(dec.around(t, x["event"]["focus"], dec.SMALL), v)]
            route = "clause"
        if len(bound) != 1:
            held.append(dict(span=v, reason="no_unique_owner", candidates=[x["id"] for x in bound],
                             observation=obs))
            for x in bound:
                x["flags"].add("numeric_owner_unclear")
            continue
        card = bound[0]
        card["amounts"].append(dict(scope=route, **obs))
        if obs["issues"]:
            card["flags"].add("numeric_basis_review")
    return held


def review_links(candidate, first, second):
    return dict(
        rule=sorted({r["id"] for r, _, _ in candidate["current"]}),
        act=sorted({a["id"] for _, a, _ in candidate["current"]}),
        group_votes={r["id"]: first["rule/" + r["id"]] for r, _, _ in candidate["current"]},
        act_votes={a["id"]: second["act/" + a["id"]] for _, a, _ in candidate["current"]})


def authorization_barriers(card):
    """Facts about the readout. This module has no option for issuing legal or business answers."""
    reasons = set()
    if card["flags"]:
        reasons.add("semantic_flags")
    vote = card["review"]
    for level in ("group_votes", "act_votes"):
        if not vote[level]:
            reasons.add("review_absent")
        for v in vote[level].values():
            if not v["usable"] or v["tag"] == "待定":
                reasons.add("review_inconclusive")
            elif v["tag"] in reviews.BAD:
                reasons.add("review_objection")
    if not card["blind"].get("modal_match") or card["blind"]["status"] != "aligned":
        reasons.add("second_read_mismatch")
    if any(f["status"] not in {"same", "neither"} for f in card["blind"]["fields"].values()):
        reasons.add("role_variance")
    return sorted(reasons)


def make_card(c, candidate, blind, first, second):
    t, h = c["T"]["span"][2], candidate["focus"]
    links, prior = candidate["current"], candidate["prior"]
    ident = "act-" + sg.digest(sg.pack([align.source(c), h]))[:24]
    base, fresh = role_sets(candidate)
    event, repairs, flags = core(c, candidate, base, fresh)
    matches = align.match(candidate, blind)
    proposed = event["actors"]
    corroboration = unique(s for r, _ in matches for s in r["s"])
    owner = scope.classify(t, c, h, proposed, links[0][0]["via"] if links else "未知", base, corroboration)
    event["actors"] = owner["owners"]
    flags.update(owner["problems"])
    repairs.update(owner["changes"])
    containers, embedded = adjust_roles(c, candidate, event, flags, repairs)
    exceptions = exception_scope(c, ident, event, flags, repairs)
    if any(v not in fresh["exceptions"] for v in event["exceptions"]):
        repairs.add("exception_from_source")
    comparison = align.comparison(event, matches)
    if comparison["status"] != "no_match" and comparison["fields"]["actors"]["status"] == "different":
        flags.add("independent_actor_conflict")
    if c["T"]["flags"]:
        flags.add("source_flags")
    if re.search(r"学习资料|参考材料|培训资料|征求意见稿", c["T"]["title"]):
        flags.add("source_genre_review")
    if owner["topics"]:
        flags.add("non_agent_topic")
    if not links:
        flags.add("independent_review_missing")
    local = []
    contextual = []
    errors = []
    for r, a, _ in links:
        for x in [*r["issues"], *a["issues"]]:
            errors.append(x)
            flags.add("input_" + x["code"])
        for item in scope.references(t, r["link"]):
            if item not in local:
                local.append(item)
                if item["state"] == "inspect" or item["link"] == "possessive_candidate":
                    flags.add("coreference_pending")
        for triplet in r["ref"]:
            if triplet not in contextual:
                contextual.append(triplet)
    if contextual:
        flags.add("context_use_pending")
    if c["links"] and any(r["status"] in ("unresolved", "inspect_scope", "multiple_definitions",
                                            "outside_window", "missing_in_carrier") for r in c["links"]):
        flags.add("unresolved_cross_reference")
    if any(x["kind"] == "citation" for x in c["links"]):
        flags.add("cited_scope_review")
    if any(z["kind"] == "pronoun" and dec.contains(dec.around(t, h), z["quote"]) for z in c["clues"]) and not local:
        flags.add("unresolved_pronoun")
    if any(dec.contains(dec.around(t, h), ctx.span(t, m)) for m in REFERENCED.finditer(t)):
        flags.add("external_reference")
    review = review_links(candidate, first, second)
    return dict(id=ident, source=align.source(c), event=event, origin=dict(
                    current=[a["id"] for _, a, _ in links], previous=[p["id"] for p in prior]),
                sentence=dec.around(t, h), bodies=unique(a["b"] for _, a, _ in links),
                num=unique(v for _, a, _ in links for v in a["num"]), amounts=[],
                object_options=unique(v for _, a, _ in links for v in a["alt"]),
                subjects=owner, embedded=embedded, lists=containers, conditional=candidate["group"],
                exceptions=exceptions, coreference=local, supplemental=contextual, evidence_issues=errors,
                blind=comparison, review=review, repairs=repairs, flags=flags, status="candidate")


def bundles(c, draft, cards, held):
    """Map complete rule groups to action occurrences, including splits, alternatives and retained tails."""
    by_act = defaultdict(list)
    for card in cards:
        for k in card["origin"]["current"]:
            by_act[k].append(card["id"])
    out = []
    for r in draft["rules"]:
        children = []
        for a in r["acts"]:
            targets = by_act[a["id"]]
            relation = "single"
            if len(targets) > 1:
                q = a["h"][2] if a["h"] else ""
                relation = "any" if ("或者" in q or "或是" in q) else "coordinated"
            tails = [v["type"] for v in held if v["act"] == a["id"]]
            ensure(targets or tails, "Orphaned action")
            children.append(dict(act=a["id"], candidates=targets, logic=relation,
                                 evidence=a["h"], body=a["b"], separate=tails))
        out.append(dict(id=r["id"], conditions=r["cond"], join=r["join"], actions=children,
                        original_actor=r["s"], original_mode=r["m"], op=r["op"],
                        review_only=True, raw_rule_index=r["index"]))
    return out


def clause(c, primary, blind, prior, first, second):
    candidates, held = align.align(c, primary, prior)
    cards = [make_card(c, e, blind, first, second) for e in candidates]
    numeric_held = amounts(c, cards)
    groups = bundles(c, primary, cards, held)
    for card in cards:
        event = card["event"]
        if event["kind"] == "后果":
            card["flags"].add("consequence_branch_review")
        if not card["bodies"] or not any(dec.contains(b, event["focus"]) for b in card["bodies"]):
            card["flags"].add("body_requires_multiple_spans")
        if len(card["object_options"]) == 1:
            card["flags"].add("unpaired_object_option")
        if card["num"] and not card["amounts"]:
            card["flags"].add("numeric_owner_unproven")
        card["flags"], card["repairs"] = sorted(card["flags"]), sorted(card["repairs"])
        card["barriers"] = authorization_barriers(card)
        card["status"] = "needs_review" if card["barriers"] else "ready_for_independent_read"
        card["human_approval"] = False
        card["version_approval"] = False
    return dict(source=c["T"], context=c["context"], links=c["links"], clues=c["clues"], groups=groups,
                cards=cards, held=held, numeric_held=numeric_held, released=False)


def generate(cases, decoded, review):
    # Access operational votes only. Hidden answers and the scores of the diagnostic
    # questions cannot contribute content to an action or change its disposition.
    prev = align.previous(cases)
    out = {}
    for sid, c in cases.items():
        first = {k: v for k,v in review["round1"]["votes"][sid].items() if k.startswith("rule/")}
        second = {k: v for k,v in review["round2"]["votes"][sid].items() if k.startswith("act/")}
        out[sid] = clause(c, decoded["runs"]["whole"][sid], decoded["runs"]["blind"][sid],
                          prev[sid], first, second)
    return dict(version="whole-1", source=ctx.gate.SOURCE_SHA, previous=align.PREVIOUS,
                packet=sg.digest(sg.pack(cases)), decoded=sg.digest(sg.pack(decoded)),
                cases=out, released=0, authority="draft_only")


def rebuild():
    from caac_whole_tasks import RAW
    review = reviews.replay()
    cases = ctx.read(ctx.CONTEXT)["cases"]
    decoded = dec.build(cases, ctx.read(RAW))
    return generate(cases, decoded, review), decoded, review


def describe(out):
    for family in ("Q", "U"):
        cards = [e for s, c in out["cases"].items() if s.startswith(family) for e in c["cards"]]
        print(family, len(cards), Counter(e["status"] for e in cards))
        print(Counter(x for e in cards for x in e["repairs"]))
        print(Counter(x for e in cards for x in e["barriers"]))


if __name__ == "__main__":
    dataset, data, checked = rebuild()
    sg.save(OUT, dataset)
    describe(dataset)
