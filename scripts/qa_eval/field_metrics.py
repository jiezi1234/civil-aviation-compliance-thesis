"""Prespecified paired denominators. Controls and repeat runs stay outside the primary endpoint."""

from collections import Counter
from math import ceil
from statistics import mean, median

from .field_protocol import ARMS, MAIN
from .metrics import ratio
from .paired_analysis import exact
from .paired_run import calls
from .protocol import check

LABELS = {
    "N": "自然单问",
    "M": "比较与多条件",
    "L": "按线索找依据",
    "C": "缺条件后补充",
    "T": "连续追问",
    "I": "闲聊后接续",
    "D": "日常沟通",
    "U": "依据不足与部分回答",
    "B": "去掉闲聊",
    "S": "完整单问",
    "R": "重复测试",
    "V": "版本辨析",
    "G": "跨条路径",
}


def passed(grades):
    return bool(grades) and all(t["passed"] for t in grades)


def pairs(keys, flags):
    """False → True is gain, True → False is loss. Include ties and handle an empty eligible stratum."""
    cells = {k: [] for k in ("both", "gain", "loss", "neither")}
    for key in sorted(keys):
        a, b = flags(key)
        cells["both" if a and b else "gain" if b else "loss" if a else "neither"].append(key)
    win, lose = len(cells["gain"]), len(cells["loss"])
    n = sum(map(len, cells.values()))
    check(len(set(keys)) == n, "Repeated pair")
    return dict(
        n=n,
        cells=cells,
        before=len(cells["both"]) + lose,
        after=len(cells["both"]) + win,
        delta=win - lose,
        delta_pp=round(100 * (win - lose) / n, 2) if n else None,
        exact=round(exact(win, lose), 7) if n else None,
    )


def runtime(turns):
    times = sorted(t["ms"] for t in turns)
    stages = Counter()
    for t in turns:
        s = t["runtime"].get("inference", {})
        stages.update(
            chat=len(s.get("chat_stages", [])),
            embedding=s.get("embeddings", 0),
            failed=s.get("failed", 0),
            rejected=len(s.get("rejected_stages", [])),
        )
    count = sum(calls(t) for t in turns)
    check(count == sum(stages.values()), "Stage total")
    return dict(
        n=len(turns),
        calls=count,
        stages=dict(stages),
        median_ms=round(median(times), 2),
        p95_ms=times[ceil(len(times) * 0.95) - 1],
        decisions=dict(Counter(t["status"] for t in turns)),
        fallback=ratio(t["runtime"].get("fallback") for t in turns),
        degraded=ratio(t.get("degraded") for t in turns),
        tools=dict(Counter(z["tool"] for t in turns for z in t["runtime"].get("tools", []))),
    )


def retrieval(probes):
    result = {}
    for which in ("vector", "keyword", "hits"):
        batch = [j["ranks"][which] for j in probes]
        result[which] = {k: ratio(r[k] for r in batch) for k in ("first", "full5", "full20")}
        result[which].update({k: round(mean(r[k] for r in batch), 6) for k in ("recall5", "rr20")})
    return result | dict(
        read=ratio(t["read"] for t in probes),
        cited=ratio(t["cited"] for t in probes),
        correct=ratio(t["passed"] for t in probes),
        after_read=ratio(t["passed"] for t in probes if t["read"]),
        after_cited=ratio(t["passed"] for t in probes if t["cited"]),
        failure_by_stage=dict(
            Counter(
                "未读齐" if not t["read"] else "读齐未引齐" if not t["cited"] else "引齐仍未答对"
                for t in probes
                if not t["passed"]
            )
        ),
    )


def interruptions(scores):
    keys = sorted(k for k in scores if k.startswith("I"))

    def sub(keys):
        def control(k):
            return scores["B" + k[1:]]

        def target(k):
            return control(k)[-1]["passed"], scores[k][-1]["passed"]

        eligible = [k for k in keys if scores[k][0]["passed"] and control(k)[0]["passed"]]

        def mid(k):
            return scores[k][1:-1]

        return dict(
            first=ratio(scores[k][0]["passed"] for k in keys),
            baseline_first=ratio(control(k)[0]["passed"] for k in keys),
            social=ratio(t["passed"] for k in keys for t in mid(k)),
            natural=ratio(passed(mid(k)) for k in keys),
            preserved=ratio(all(t["unchanged"] for t in mid(k)) for k in keys),
            preserved_turns=ratio(t["unchanged"] for k in keys for t in mid(k)),
            next_pair=pairs(keys, target),
            after_good_first=pairs(eligible, target),
            business=ratio(scores[k][0]["passed"] and scores[k][-1]["passed"] for k in keys),
            sessions=ratio(passed(scores[k]) for k in keys),
            initial_fail=ratio(not scores[k][0]["passed"] for k in keys),
            next_if_first_ok=ratio(scores[k][-1]["passed"] for k in keys if scores[k][0]["passed"]),
            next_if_same=ratio(scores[k][-1]["passed"] for k in keys if all(t["unchanged"] for t in mid(k))),
            next_if_changed=ratio(
                scores[k][-1]["passed"] for k in keys if any(not t["unchanged"] for t in mid(k))
            ),
            both_paths=pairs(keys, lambda k: (passed(control(k)), passed(scores[k]))),
        )

    check(len(keys) == 24 and all(len(scores["B" + k[1:]]) == 2 for k in keys), "Interruption pairing")
    return dict(all=sub(keys), pending=sub(keys[:8]), reference=sub(keys[8:16]), chat=sub(keys[16:]))


def repetition(scores, runs):
    keys = sorted(k for k in scores if k.startswith("R"))
    observed = [(runs[k[1:]][n], runs[k][n]) for k in keys for n in range(len(runs[k]))]
    return dict(
        pairs=pairs(keys, lambda k: (passed(scores[k[1:]]), passed(scores[k]))),
        same_action=ratio(a["decision"]["action"] == b["decision"]["action"] for a, b in observed),
        same_answer=ratio(a["answer"] == b["answer"] for a, b in observed),
        same_cites=ratio(
            [x["unit_id"] for x in a["citations"]] == [x["unit_id"] for x in b["citations"]]
            for a, b in observed
            if a["citations"] or b["citations"]
        ),
    )


def stats(scores, runs):
    primary = {k: v for k, v in scores.items() if k[0] in MAIN}
    turns = [t for ts in primary.values() for t in ts]
    live = [t for k in primary for t in runs[k]]
    first = [ts[0] for k, ts in primary.items() if k[0] in "NML"]
    queries = [k for k in primary if primary[k][0]["kind"] == "ask"]
    check(
        (len(primary), len(turns), len(first), len(queries)) == (120, 232, 52, 20),
        "Prespecified denominators",
    )
    daily = [t for t in turns if t["kind"] == "social"]
    follow = [ts for k, ts in primary.items() if k[0] == "T"]
    positive = [t for t in turns if t["kind"] == "answer"]
    business = [t for t in turns if t["kind"] != "social"]
    verdicts = {
        kind: ratio(t["passed"] for t in turns if t["kind"] == kind)
        for kind in ("answer", "ask", "social", "partial", "unknown")
    }
    outcomes = {g: ratio(passed(ts) for k, ts in scores.items() if k[0] == g) for g in LABELS}
    missed = Counter(j["event"] if j["event"] != "ok" else "gate" for j in turns if not j["passed"])
    result = dict(
        primary=ratio(passed(ts) for ts in primary.values()),
        turns=ratio(t["passed"] for t in turns),
        business=ratio(t["passed"] for t in business),
        groups=outcomes,
        tasks=verdicts,
        true_answer=ratio(j["passed"] for j in positive if j["action"] == "answer"),
        answered=ratio(t["action"] == "answer" for t in positive),
        sources=ratio(bool(t["cited"]) for t in positive),
        after_read=ratio(t["passed"] for t in positive if t["read"]),
        technical=ratio(t["technical"] for t in turns),
        affected=ratio(any(t["technical"] for t in ts) for ts in primary.values()),
        integrity=ratio(t["integrity"] for t in turns),
        citations=ratio(x for t in turns for x in t["verified"]),
        faithful=ratio(t["faithful"] for t in turns if t["faithful"] is not None),
        faithful_business=ratio(t["faithful"] for t in positive if t["faithful"] is not None),
        support=dict(Counter(t["support"] for t in turns)),
        retrieval=retrieval(first),
        failures=dict(missed),
        runtime=runtime(live),
        full=runtime([t for ts in runs.values() for t in ts]),
        clarify=dict(
            requested=ratio(primary[k][0]["action"] == "clarify" for k in queries),
            valid=ratio(primary[k][0]["passed"] for k in queries),
            precision=ratio(t["kind"] == "ask" and t["passed"] for t in business if t["action"] == "clarify"),
            extra=ratio(t["action"] == "clarify" for t in business if t["kind"] != "ask"),
            second=ratio(primary[k][-1]["passed"] for k in queries),
            resumed=ratio(primary[k][-1]["passed"] for k in queries if primary[k][0]["passed"]),
            completed=ratio(primary[k][0]["passed"] and primary[k][-1]["passed"] for k in queries),
            full_vs_followup=pairs(
                [k for k in queries if k.startswith("C")],
                lambda k: (scores["S" + k[1:]][0]["passed"], scores[k][-1]["passed"]),
            ),
        ),
        dialogue=dict(
            by_round=[ratio(ts[n]["passed"] for ts in follow) for n in range(3)],
            continuation=ratio(t["passed"] for ts in follow for t in ts[1:]),
            after_exact=ratio(ts[i]["passed"] for ts in follow for i in [1, 2] if passed(ts[:i])),
            groups=[ratio(passed(primary[f"T{i:02}"]) for i in range(n, n + 4)) for n in (1, 5, 9)],
            daily=ratio(t["passed"] for t in daily),
            smalltalk=ratio(
                t["passed"] for k, ts in primary.items() if k[0] == "D" for t in ts if t["kind"] == "social"
            ),
            chat_only=ratio(passed(primary[f"D{i:02}"]) for i in range(1, 9)),
            pivot=ratio(primary[f"D{i:02}"][-1]["passed"] for i in range(9, 13)),
            local=ratio(t["action"] == "conversation" for t in daily),
            interruptions=interruptions(scores),
        ),
        comparison=dict(
            single=ratio(passed(primary[f"M{i:02}"]) for i in range(1, 11)),
            multi=ratio(passed(primary[f"M{i:02}"]) for i in range(11, 17)),
        ),
        versions=dict(
            ask=ratio(ts[0]["passed"] for k, ts in scores.items() if k[0] == "V" and len(ts) > 1),
            original=ratio(ts[-1]["passed"] for k, ts in scores.items() if k[0] == "V"),
        ),
        repeats=repetition(scores, runs),
    )
    return result


def summarize(results, runs):
    def select(groups):
        return [k for k in results["before"] if k[0] in groups]

    def pair(groups):
        return pairs(select(groups), lambda k: [passed(results[a][k]) for a in ARMS])

    arms = {a: stats(results[a], runs[a]) for a in ARMS}
    contrasts = {g: pair(g) for g in LABELS}
    by_session = pair(MAIN)
    by_post = pairs(select("I"), lambda k: [results[a][k][-1]["passed"] for a in ARMS])
    check(all(arms[a]["primary"]["n"] == by_session[a] for a in ARMS), "Paired score drift")
    return dict(
        arms=arms,
        paired=by_session,
        groups=contrasts,
        post=by_post,
        singles=pair("NML"),
        multi=pair("CTIU"),
        standard="整段会话全部轮次通过，专项单列",
    )
