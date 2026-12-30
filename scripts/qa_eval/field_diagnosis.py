"""Post-test diagnostics only. They never enter scores, locks, prompts or the API."""

from collections import Counter
from types import SimpleNamespace

from .field_protocol import ARMS, MAIN, fixed
from .protocol import check
from .metrics import ratio


def flips(stats, scores, records):
    """Show the first failed turn on each losing side. Rank and read are independently observed."""

    def failure(arm, k):
        j = next(i for i, x in enumerate(scores[arm][k]) if not x["passed"])
        t = records[arm][k][j]
        fail = scores[arm][k][j]
        return dict(
            key=k,
            arm=arm,
            turn=j + 1,
            status=t["status"],
            reason=t["decision"]["reason"],
            event=fail["event"],
            read=fail["read"],
            ranks=fail["ranks"]["hits"],
            cited=fail["cited"],
        )

    return {
        a: [failure(a, k) for k in stats["paired"]["cells"][group]]
        for a, group in zip(ARMS, ("gain", "loss"), strict=True)
    }


def address_probe(plan, losses, rows):
    """Replay only the directory on the reference IDs, never claim they were the model's hidden selection."""
    from qa_dev.documents import Directory
    from qa_dev.docnames import selectors
    from .field_run import digest
    import qa_dev
    from pathlib import Path

    check(
        digest(Path(qa_dev.__file__).parent) == fixed()["code"]["after"],
        "Diagnostic requires the registered service",
    )
    cat = Directory(SimpleNamespace(rows=rows))
    result = {}
    for loss in losses:
        k = loss["key"]
        e = plan[k][loss["turn"] - 1]
        query = e["message"]
        accepted = {u for g in e["goal"] for u in g["accepted"]}

        def examine(x):
            return (x.pending or {}).get("slot") or x.state if x else None

        result[k] = dict(
            selectors=[
                list(z) if j < 2 else [list(pair) for pair in z] for j, z in enumerate(selectors(query))
            ],
            by_message=examine(cat.locate(query)),
            by_reference={u: examine(cat.citation_check([u], query)) for u in sorted(accepted)},
        )
    return result


def diagnose(stats, scores, records):
    pairs = flips(stats, scores, records)
    result = {}
    for a in ARMS:
        primary = {k: ts for k, ts in scores[a].items() if k[0] in MAIN}
        continuation = {k: ts for k, ts in primary.items() if k.startswith("I")}
        source_first = [k for k in primary if k[0] in "NML"]
        outcome = []
        for k, ts in continuation.items():
            clean = scores[a]["B" + k[1:]]
            toggle = all(x["unchanged"] for x in ts[1:-1])
            outcome.append(
                dict(
                    key=k,
                    clean="B" + k[1:],
                    preserved=toggle,
                    initial=ts[0]["passed"],
                    control_initial=clean[0]["passed"],
                    social=all(t["passed"] for t in ts[1:-1]),
                    next=ts[-1]["passed"],
                    control_next=clean[-1]["passed"],
                    error=ts[-1]["event"],
                    returned=records[a][k][-1]["decision"]["reason"],
                )
            )
        failures = [(k, n, j) for k, ts in primary.items() for n, j in enumerate(ts) if not j["passed"]]
        firsts = [
            (k, next(n for n, j in enumerate(ts) if not j["passed"]))
            for k, ts in primary.items()
            if any(not j["passed"] for j in ts)
        ]
        version = [
            (k, i + 1)
            for k, i, t in failures
            if records[a][k][i]["decision"]["reason"] == "ambiguous_version"
        ]
        result[a] = dict(
            paired=sorted(outcome, key=lambda x: x["key"]),
            flips=pairs[a],
            flip_reasons=dict(Counter(t["reason"] for t in pairs[a])),
            first_issue=dict(Counter(primary[k][n]["event"] for k, n in firsts)),
            version_prompts=[list(x) for x in sorted(version)],
            alternative=[k + "." + str(n + 1) for k, n, j in failures if j["event"] == "alternative"],
            lexical=ratio(not primary[k][0]["missing"] for k in source_first),
            format_fails=sum(
                1 for k, i, _ in failures if records[a][k][i]["decision"]["reason"] == "invalid_response"
            ),
            overask_answer=[
                f"{k}.{i + 1}" for k, i, j in failures if j["kind"] == "answer" and j["action"] == "clarify"
            ],
            state=Counter(
                ("保留" if t["preserved"] else "变化") + ("且答对" if t["next"] else "且未答对")
                for t in outcome
            ),
        )
        result[a]["state"] = dict(result[a]["state"])
    return result
