"""Offline scoring. No imports from the serving logic, no reuse of its comparison IDs."""

from collections import Counter

from .protocol import check, norm


def quoted(turn, address):
    """Each item must be contained in this turn's exact read, even when E1 was reused."""
    check(set(address) == {"ref", "start", "end"}, "Wrong location shape")
    matched = [c for c in turn["citations"] if c["ref"] == address["ref"]]
    check(len(matched) == 1, "Unknown proof")
    cite = matched[0]
    a, b = address["start"], address["end"]
    check(
        type(a) is int and type(b) is int and cite["start"] <= a < b <= cite["end"], "Offsets escaped source"
    )
    raw = cite["focus"][a - cite["start"] : b - cite["start"]]
    check(f"[{cite['ref']}] {raw}" in turn["answer"], "Proof not displayed verbatim")
    return raw


def audit_turn(t, messages):
    b = t.get("breakdown")
    if not b:
        return []
    check(t["status"] in ("source_only", "partial") and t["citations"], "No sources")
    check(b["complete"] == (t["status"] == "source_only") == (not b["gaps"]), "Mismatched coverage")
    check(len({c["doc_version_id"] for c in t["citations"]}) == 1, "Mixed comparison")
    check(1 <= len(b["items"]) <= 6, "Item limit")
    spans = [*b["common"]]
    for x in b["common"]:
        quoted(t, x)
    records = []
    for i, item in enumerate(b["items"], 1):
        label = item["label"]
        if b["group"]:
            check(label == f"情形{i}" and any(b["group"] in m for m in messages), "Invented group")
        else:
            check(any(label in m for m in messages), "Invented label")
        check(label in t["answer"], "Missing label")
        spans.extend(item["evidence"])
        if not item["evidence"]:
            check(label in b["gaps"], "Unstated gap")
        evidence = [quoted(t, x) for x in item["evidence"]]
        records.append(dict(label=label, text="".join(evidence)))
    check(len({(x["ref"], x["start"], x["end"]) for x in spans}) <= 6, "Evidence limit")
    check({x["ref"] for x in spans} == {c["ref"] for c in t["citations"]}, "Unclaimed evidence")
    return records


def _found(words, text):
    return all(norm(w) in norm(text) for w in words)


def _distinct(wanted, proof):
    """Require an injective match, so quoting all effects under one item is not a pass."""
    if not wanted:
        return True
    return any(
        _found(wanted[0], direct) and _distinct(wanted[1:], proof[:i] + proof[i + 1 :])
        for i, direct in enumerate(proof)
    )


def status_ok(t, goal):
    state = t["status"]
    why = t["decision"]["reason"]
    if goal in {"version", "separate", "clarify"}:
        expected = {
            "version": "ambiguous_version",
            "separate": "multiple_addresses",
            "clarify": "missing_scope",
        }
        return state == "clarify" and not t["citations"] and why == expected[goal]
    if goal == "empty":
        return (
            state == "empty"
            and why == "no_direct_evidence"
            and not t["citations"]
            and not t["decision"]["partial"]
        )
    if goal == "partial":
        return state == "partial" and why == "partial_evidence" and t["decision"]["partial"] is True
    return (
        state == goal == "source_only"
        and t["decision"]["action"] == "answer"
        and not t["decision"]["partial"]
        and not t.get("candidate_only")
    )


def assess(case, turns, rows):
    check(len(turns) == len(case["messages"]), "Invalid round count")
    uid = case["unit_id"]
    check(case["digest"] == rows[uid]["body_sha256"], "Changed target")
    for i, t in enumerate(turns):
        check(t["history_ok"], "History mismatch")
        records = audit_turn(t, case["messages"][: i + 1])
    t = turns[-1]
    reasons = []
    first = case.get("first", "")
    if first:
        head = turns[0]
        if first == "version":
            valid = status_ok(head, first)
        elif first == "source":
            valid = status_ok(head, "source_only") and [c["focus"] for c in head["citations"]] == [
                rows[uid]["body_text"]
            ]
        else:
            check(first == "compare", "Unexpected prefix")
            valid = status_ok(head, "source_only") and all(
                _found(row, head["answer"]) for row in case["claims"]
            )
        if not valid:
            reasons.append("首轮未满足预期")
    if not status_ok(t, case["expected"]):
        reasons.append("决策不符")
    if case["claims"]:
        if {c["unit_id"] for c in t["citations"]} != {uid}:
            reasons.append("目标条文缺失或混入其他条文")
        original = "".join(c["focus"] for c in t["citations"])
        if not all(_found(claim, original) for claim in case["claims"]):
            reasons.append("引文缺要点")
        if case["notes"] == "原文查询":
            if original != rows[uid]["body_text"]:
                reasons.append("原文不全")
        elif not all(_found(claim, t["answer"]) for claim in case["claims"]):
            reasons.append("回答缺要点")
    if any(g not in t.get("unanswered", "") or g not in t["answer"] for g in case["gaps"]):
        reasons.append("未逐项说明缺口")
    # Old and new responses share the answer/excerpt test. A separate stricter
    # test is possible for the release which exposes per-item offsets.
    aligned = None
    if case["claims"] and not case["notes"]:
        aligned = False
        if records:
            distinct = list(dict.fromkeys(r["text"] for r in records if r["text"]))
            aligned = _distinct(case["claims"], distinct) and sum(not r["text"] for r in records) == len(
                case["gaps"]
            )
    elif records:
        reasons.append("非比较请求进入比较结果")
    return dict(
        passed=not reasons,
        aligned=aligned,
        issues=reasons,
        status=t["status"],
        reason=t["decision"]["reason"],
    )


def score(cases, sessions, rows):
    check({case["key"] for case in cases} == set(sessions), "Different tasks")
    results = {s["key"]: assess(s, sessions[s["key"]], rows) for s in cases}
    failures = {k: r["issues"] for k, r in results.items() if not r["passed"]}
    missing = [k for k, r in results.items() if r["aligned"] is False]
    turns = [t for seq in sessions.values() for t in seq]
    stats = [t["runtime"].get("inference", {}) for t in turns]
    return dict(
        count=len(results),
        turns=len(turns),
        passed=len(results) - len(failures),
        failures=failures,
        alignment_checks=sum(r["aligned"] is not None for r in results.values()),
        alignment_failed=missing,
        statuses=dict(Counter(t["status"] for t in turns)),
        verified_citations=sum(len(t["citations"]) for t in turns),
        chat=sum(len(e.get("chat_stages", [])) for e in stats),
        embedding=sum(e.get("embeddings", 0) for e in stats),
        rejected_or_failed=sum(e.get("failed", 0) + len(e.get("rejected_stages", [])) for e in stats),
    ), results
