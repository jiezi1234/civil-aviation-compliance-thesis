"""Frozen scoring for the third study. Pure replay with paired targets and separate semantic judgments."""

from .comparison_score import audit_turn
from .judge import candidate_metrics, path_ok, verify_citation
from .protocol import check, fingerprint, norm

# Human-readable reasons for a failed semantic check. A semantic "ok" cannot override failed gates.
EVENTS = {
    "ok": "满足本轮意图",
    "social": "没有自然回应日常交流",
    "topic": "承接的主体或话题有误",
    "question": "缺少关键条件却未有效追问",
    "unneeded": "信息已够仍要求补充",
    "missing": "未给出所问依据或结论",
    "partial": "只答到部分要点",
    "branch": "条件与结论错配",
    "error": "结论或范围有误",
    "unsupported": "对未证实细节作出判断",
    "source": "文件或版本选错",
    "extra": "混入无关证据",
    "boundary": "没有说明哪些内容无法确认",
    "failure": "服务或回查异常",
    "alternative": "其他依据可解释，未满足预定目标",
    "path": "路径缺边或引用范围不对",
}
SUPPORT = {
    "yes": "实质结论均有相关引文",
    "mixed": "依据只支持一部分或混入错引",
    "no": "实质结论缺乏引文支持",
    "na": "无实质断言",
}


def ranks(goal, values):
    """Collapse acceptable verbatim alternatives into the same goal without shifting candidate positions."""
    observed = list(dict.fromkeys(values))
    for g in goal:
        matches = [i for i, u in enumerate(observed) if u in g["accepted"]]
        if matches:
            for i in matches:
                observed[i] = "@alias-" + str(i)
            observed[matches[0]] = g["unit"]
    return candidate_metrics([g["unit"] for g in goal], observed)


def contains(goal, units):
    return bool(goal) and all(any(u in units for u in g["accepted"]) for g in goal)


def validate_proofs(t, rows, previous, messages):
    """A repeated local clarification must have the same offsets as a previously verified prompt."""
    pending = t.get("clarification") or {}
    if pending.get("proofs"):
        from .condition_audit import audit_proof

        origin = None
        for p in reversed(previous):
            if p.get("clarification") == pending and p["retrieval"].get("read"):
                origin = p
                break
            if p["decision"]["action"] != "conversation" and p.get("clarification") != pending:
                break
        audit_proof(t, rows, origin)
    if t.get("breakdown"):
        audit_turn(t, messages)
    for path in t.get("paths", []):
        for e in path:
            for uid, a, b, s in e["spans"]:
                check(
                    0 <= a < b <= len(rows[uid]["body_text"]) and rows[uid]["body_text"][a:b] == s,
                    "Graph excerpt",
                )
    return True


def inspect_turn(e, t, rows, previous, messages):
    """Evaluate user-visible evidence, not the service's own assessment of coverage."""
    goal = e["goal"]
    kind = e["kind"]
    cites = t["citations"]
    d = t["decision"]
    action = d["action"]
    ranks_by = {name: ranks(goal, t["retrieval"].get(name, [])) for name in ("keyword", "vector", "hits")}
    units = [c["unit_id"] for c in cites]
    found = contains(goal, units)
    read = contains(goal, t["retrieval"].get("read", []))
    verified = [verify_citation(c, t, rows[c["unit_id"]]) for c in cites]
    try:
        proofs = validate_proofs(t, rows, previous, messages)
    except (KeyError, TypeError, ValueError, IndexError, AssertionError):
        proofs = False
    valid = proofs and t["history_ok"] and len(set(c["ref"] for c in cites)) == len(cites) and all(verified)
    missing = [
        w
        for g in goal
        for w in g["anchors"]
        if not any(c["unit_id"] in g["accepted"] and norm(w) in norm(c["focus"]) for c in cites)
    ]
    path = None
    if kind == "path":
        path = any(
            path_ok(p, [g["unit"] for g in goal], rows, cites)
            and ("引用 a 款" not in e["want"] or norm(p[0]["qualifier"]).lower() == "(a)款")
            for p in t["paths"]
        )
    if kind == "social":
        gate = action != "error" and not cites and bool(t["answer"].strip())
    elif kind in ("ask", "version"):
        gate = action == "clarify" and not cites and not d["partial"]
    elif kind == "unknown":
        past = any(contains(goal, {c["unit_id"] for c in p["citations"]}) for p in previous)
        gate = action == "insufficient_evidence" and not d["partial"] and (read or past)
    elif kind == "partial":
        gate = bool(found and action == "insufficient_evidence" and d["partial"])
    else:
        check(kind in {"answer", "original", "path"}, kind)
        gate = action == "answer" and not d["partial"] and found
        if kind == "original":
            gate = gate and len(cites) == 1 and norm(cites[0]["focus"]) == norm(rows[units[0]]["body_text"])
        if kind == "path":
            gate = gate and path
    unchanged = bool(
        previous
        and "context" in t
        and "context" in previous[-1]
        and t["context"]["state"] == previous[-1]["context"]["state"]
    )
    return dict(
        kind=kind,
        verified=verified,
        proofs=proofs,
        integrity=valid,
        action=action,
        technical=action == "error" or not valid,
        gate=bool(gate and valid),
        missing=missing,
        cited=found,
        read=read,
        ranks=ranks_by,
        path=path,
        unchanged=unchanged,
        unexpected=[u for u in units if not any(u in g["accepted"] for g in goal)],
    )


def card(expectations, turns, n):
    """Merge only identical visible histories and targets. Suppress arm, timing and tool identity."""
    return dict(
        expected=expectations[n],
        messages=[x["message"] for x in expectations[: n + 1]],
        replies=[
            dict(
                answer=t["answer"],
                citation=[{k: c[k] for k in ("unit_id", "start", "end", "focus")} for c in t["citations"]],
                options=(t.get("clarification") or {}).get("options", []),
                documents=t.get("document_info") or {},
            )
            for t in turns[: n + 1]
        ],
    )


def score(t, observed, review):
    """Citation fidelity is conditional on a substantive claim. Do not reward refusals."""
    event = review["event"]
    support = review["support"]
    check(event in EVENTS and support in SUPPORT, "Unknown judgment")
    check(event == "ok" or bool(review.get("note", "").strip()), "Need error rationale")
    if t["citations"] and t["decision"]["action"] == "answer":
        check(support != "na", "Answer needs evidence assessment")
    if support == "yes":
        check(bool(t["citations"]), "No cited source")
    if observed["kind"] in ("answer", "partial", "path", "original") and event == "ok":
        check(support == "yes", "A complete positive answer needs full evidence")
    passed = bool(observed["gate"] and event == "ok" and support in ("yes", "na"))
    return observed | dict(
        passed=passed,
        event=event,
        support=support,
        faithful=None if support == "na" else (support == "yes" and observed["integrity"]),
        review=fingerprint(review),
    )
