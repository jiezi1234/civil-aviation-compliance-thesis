"""Attach validated occurrences to the existing guard, evidence and actor pipeline."""
from collections import Counter
from contextlib import closing
import sqlite3

import caac_actions as actions
import caac_action_scope as scope
import caac_context as context
import caac_fact_guard as guard
import caac_evidence_links as ev
import caac_prompt_pilot as p

graph = ev.graph


def inventory(job, rec):
    found = actions.candidates(job)
    ev.check(found == rec["candidates"], "Candidate inventory changed")
    last = rec["rounds"][-1]
    result = actions.check(job, last["rows"], last["skip"], found)
    ev.check(result["positions"] == last["positions"] and result["coverage"] == last["coverage"]
             and result["items"] == p.stripped(last["items"]), "Position or anchor drift")
    details, groups = scope.organize(job, result["positions"], result["items"])
    for err in result["issues"]:
        part, _, name = err.partition(":")
        if part.isdigit():
            if int(part) in details:
                details[int(part)]["warnings"].append(name)
        else:
            entry = found.get(name)
            for i, d in details.items():
                if not entry or result["positions"][i]["target"] == entry["target"]:
                    if entry and part == "check_parallel":
                        seg = p.targets(job)[entry["target"]]
                        x = entry["a"] + seg["start"]
                        if not d["clause"]["start"] <= x < d["clause"]["end"]:
                            continue
                    d["warnings"].append(err)
    for i, d in details.items():
        for flag in last["issues"]:
            if flag == f"{i}:check_time_scope":
                d["warnings"].append("check_time_scope")
        # "视情" grants discretion. A consequence or inherited obligation needs separate review.
        if "视情" in d["clause"]["text"] and result["items"][i]["kind"] == "后果":
            d["warnings"].append("discretion_or_consequence")
    return details, groups


def source_rows(plan):
    units = {s["unit_id"] for j, _ in plan for s in j["targets"]}
    path = p.DATA / graph.DATASET / "corpus.sqlite3"
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return {u: db.execute("SELECT * FROM units WHERE unit_id=?", (u,)).fetchone() for u in units}


def attach(idx, seg, fact, detail, groups):
    idx.bind(seg)
    ids = []
    def verified(span):
        loc = (span["start"], span["end"])
        sid = idx.add(seg, loc)
        ev.check(idx.spans[sid]["quote"] == span["text"], "Altered action evidence")
        ids.append(sid)
        return sid

    primary = fact["field_support"].get("focus[0]")
    word = detail["focus"]
    pair = [word["start"], word["end"]]
    if (not primary or primary["mode"] != "literal" or fact["fact"]["focus"] != word["text"]
            or not any(list(loc) == pair for loc in primary["locations"])):
        detail["warnings"].append("guard_changed_anchor")
        return
    primary["locations"] = [pair]
    primary["evidence_ids"] = sorted(set(primary["evidence_ids"] + [verified(word)]))
    for field in ("expression", "clause", "modal", "command_content"):
        if detail.get(field):
            verified(detail[field])
    if detail["branch"]:
        x, y = detail["branch"]
        ids.append(idx.add(seg, (x, y)))
    for group_id in detail["group_ids"]:
        group = groups[group_id]
        for item in group["connectors"] + group["alternatives"]:
            verified(item)
    fact["support_roles"]["action"] = sorted(set(ids))
    fact["evidence_ids"] = sorted(set(fact["evidence_ids"] + ids))


def build(plan, records):
    jobs = {job["job_id"]: job for job, _ in plan}
    ev.check(len(records) == len(jobs) == len(plan), "Incomplete inputs")
    rows, unmatched, numbers = guard.build(plan, records)
    facts, spans = ev.build(plan, rows)
    idx = ev.Index(source_rows(plan))
    details, groups = {}, {}
    for rec in records:
        if rec["state"] != "success":
            continue
        job_id = rec["job_id"]
        local, combinations = inventory(jobs[job_id], rec)
        groups.update(combinations)
        details.update({(job_id, i): item for i, item in local.items()})
    for f in facts:
        d = details.get((f["job_id"], f["index"]))
        if f["status"] == "quarantine" or f["fact"]["kind"] not in actions.NORM:
            continue
        if d:
            f["action"] = d
            attach(idx, p.targets(jobs[f["job_id"]])[f["target"]], f, d, groups)
    linked, expanded, refs, decisions = context.resolve(plan, facts, {**spans, **idx.spans})
    counts = Counter(f["action"]["action_id"] for f in linked if "action" in f)
    for f in linked:
        if f["fact"]["kind"] not in actions.NORM or f["status"] == "quarantine":
            continue
        d = f.get("action")
        if d and counts[d["action_id"]] > 1:
            d["warnings"].append("duplicate_action")
        flags = d["warnings"] if d else ["unverified_action_position"]
        if flags:
            f["status"] = "hold"
            f["remaining"] = sorted(set(f["remaining"] + flags))
    return dict(facts=linked, spans=expanded, groups=groups, references=refs, actor_decisions=decisions,
                unmatched=unmatched, constraints=numbers)


def attributes(fact, d, groups):
    """Project only attributes supported by the existing graph schema."""
    modal = (d["modal"] or {}).get("text")
    kind, mode = "obligation", "stated"
    if modal in scope.NEG:
        kind, mode = "prohibition", "must_not"
    elif modal in scope.MAY:
        kind, mode = "permission", "may"
    elif modal in scope.MUST:
        mode = "must"
    elif modal in ("不", "未", "无需", "不必"):
        kind, mode = "constraint", "stated"
    attrs = dict(action_text=d["action_text"], kind=kind, modality=mode)
    if modal:
        attrs["modal_text"] = modal
    if d["action_code"]:
        attrs["action_code"] = d["action_code"]
    if d["threshold"] and d["comparison_basis"].strip():
        attrs.update(kind="constraint", modality="stated",
                     threshold=dict(d["threshold"], metric=d["comparison_basis"]))
    if fact["kind"] == "后果":
        attrs["kind"] = "consequence"
    if d["group_ids"]:
        attrs["combination_text"] = " / ".join(item["text"] for gid in d["group_ids"]
                                                for item in groups[gid]["connectors"])
    return attrs


def preview(plan, bundle):
    """Pending action subgraph. Do not publish or infer missing endpoints."""
    sources = source_rows(plan)
    output = graph.Graph()
    nodes = {}
    eligible = {f["action"]["action_id"] for f in bundle["facts"] if "action" in f
                and not f["action"]["warnings"] and f["status"] in ("direct", "multi")}
    # A partially supported choice must never appear to be the only permitted route.
    while True:
        previous = len(eligible)
        for group in bundle["groups"].values():
            if not set(group["members"]) <= eligible:
                eligible.difference_update(group["members"])
        if len(eligible) == previous:
            break
    withheld = []
    for f in bundle["facts"]:
        d = f.get("action")
        if not d or d["action_id"] not in eligible:
            continue
        raw, row = f["fact"], sources[f["unit_id"]]
        ev_id, clause = output.provenance(row, raw["source_span"])
        attrs = attributes(raw, d, bundle["groups"])
        identity = [clause, d["action_id"]]
        node = output.node("Requirement", identity, attrs, ev_id)
        nodes[d["action_id"]] = node
        output.link("STATES", clause, node, ev_id)
        for sid in f["evidence_ids"]:
            output.evidence[sid] = bundle["spans"][sid]
            output.node("Requirement", identity, attrs, sid)
        for field, relation in (("actors", "RESPONSIBLE"), ("recipients", "NOTIFIES")):
            if raw["kind"] == "后果":
                relation = "ENFORCED_BY" if field == "actors" else "TARGETS_PARTY"
            for i, name in enumerate(raw[field]):
                if relation == "NOTIFIES" and raw["focus"] not in (
                        "报告", "上报", "报送", "抄送", "通知", "公告", "报", "提出", "提交", "发出",
                        "颁发", "出具", "移交", "移送", "送达", "要求", "投保", "通报", "签发"):
                    withheld.append(dict(fact_id=f["fact_id"], field=f"{field}[{i}]",
                                         reason="recipient_or_object"))
                    continue
                support = f["field_support"].get(f"{field}[{i}]")
                if not support or (support["mode"] == "literal" and len(support["locations"]) != 1):
                    continue
                version = f["doc_version_id"]
                for sid in support["evidence_ids"]:
                    actor = output.node("Actor", [version, name],
                                        dict(name=name, actor_type="原文主体", scope=version), sid)
                    extra = {"recipient_role": "unknown"} if relation == "NOTIFIES" else {}
                    output.link(relation, node, actor, sid, source_term=name, **extra)
        for gid in d["group_ids"]:
            group = bundle["groups"][gid]
            if group["axis"] != "conditions" or group["logic"] != "any":
                continue
            for n, alt in enumerate(group["alternatives"]):
                sid, _ = output.provenance(row, alt)
                cond = output.node("Condition", [clause, alt["start"], alt["end"]],
                                   dict(description=alt["text"]), sid)
                output.link("REQUIRES_CONDITION", node, cond, sid, logic_path=["any", gid, str(n)])
    return dict(graph=output.export(), action_nodes=nodes, withheld_roles=withheld,
                actions={f["action"]["action_id"]: f["action"] for f in bundle["facts"]
                         if "action" in f and f["action"]["action_id"] in nodes},
                groups={k: g for k, g in bundle["groups"].items() if set(g["members"]) <= nodes.keys()})
