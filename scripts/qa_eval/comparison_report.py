"""Offline comparison study. Recompute published scores and verify all original citations."""

import argparse
from collections import Counter
import json

from . import comparison_audit as audit, comparison_score as score
from . import condition_audit, condition_report, document_audit, document_report
from .protocol import check, fingerprint, load, norm, sha

ROOT = audit.REPORT


def stress_pass(case, turn):
    """Post-hoc diagnostics. Never pool these with newly registered tasks."""
    return (
        score.status_ok(turn, case["expected"])
        and all(norm(word) in norm(turn["answer"]) for word in case["required"])
        and case["gap"] in turn.get("unanswered", "")
        and case["gap"] in turn["answer"]
    )


def scratch(data):
    spec = audit.spec("stress")["cases"]
    failed = [c["key"] for c in spec if not stress_pass(c, data[c["key"]][-1])]
    return {"count": len(data), "passed": len(data) - len(failed), "failed": failed}


def repeated(batch, rows):
    stress = {c["key"]: c for c in audit.spec("stress")["cases"]}
    cases = {k: {c["key"]: c for c in audit.spec(k)["cases"]} for k in ("cases", "transfer")}
    doc = document_audit.fixed_cases(True)
    records = {}
    for name, key in audit.REPEAT:
        for n in range(1, 4):
            trial = f"{name}{key}-{n}"
            turns = batch[trial]
            if name == "stress":
                ok = stress_pass(stress[key], turns[-1])
            elif name == "editions":
                ok = all(document_report.complete(doc[key], i, t, rows) for i, t in enumerate(turns))
            else:
                value = score.assess(cases[audit.SETS[name]][key], turns, rows)
                ok = value["passed"] and value["aligned"]
            records[trial] = ok
    return dict(
        count=len(records), passed=sum(records.values()), failed=[k for k, x in records.items() if not x]
    )


def condition_stats(data, rows, criteria):
    results = {}
    for k, turns in data.items():
        seq = [
            condition_report.evaluate(
                criteria[condition_audit.code_for(k)], k, i, t, rows, turns[i - 2] if i > 1 else None
            )
            for i, t in enumerate(turns, 1)
        ]
        check(all(v["integrity"] for v in seq), "Condition proof changed")
        results[k] = all(v["automation"] for v in seq)
    return results


def regression(runs, rows):
    criteria = condition_audit.definitions()
    ref = {
        k: ts
        for name in ("singles", "conversations")
        for k, ts in document_audit.read("release-" + name)[0].items()
    }
    baseline = condition_stats(ref, rows, criteria)
    report = {}
    for arm in ("release", "shipping", "final"):
        data = runs[arm + "-singles"] | runs[arm + "-conversations"]
        after = condition_stats(data, rows, criteria)
        check(set(after) == set(baseline), "Comparison cohorts changed")
        report[arm] = dict(
            total=len(data),
            prior=sum(baseline.values()),
            passed=sum(after.values()),
            gains=sorted(k for k in data if after[k] and not baseline[k]),
            losses=sorted(k for k in data if baseline[k] and not after[k]),
            remaining={k: data[k][-1]["decision"]["reason"] for k in data if not after[k]},
            turns=sum(map(len, data.values())),
        )
        for block in ["documents", "editions"]:
            spec = document_audit.fixed_cases(block == "editions")
            scored = document_report.evaluate(spec, runs[arm + "-" + block], rows)
            report[arm][block] = document_report.summary(scored)
    return report


def placement(case, turns, overrides):
    """Post-run diagnostic. Common premises may support a claim but not replace its own witness."""
    goals = case["claims"]
    if case["notes"] or not goals:
        return None
    t = turns[-1]
    arms = score.audit_turn(t, case["messages"])
    order = overrides.get(case.get("origin", case["key"]), list(range(1, len(goals) + 1)))
    if len(arms) != len(order) + len(case["gaps"]):
        return False
    common = "".join(score.quoted(t, x) for x in t["breakdown"]["common"])
    for arm, idx in zip(arms, order):
        direct = arm["text"]
        goal = goals[idx - 1]
        if not direct or not any(norm(w) in norm(direct) for w in goal):
            return False
        if not all(norm(w) in norm(common + direct) for w in goal):
            return False
    return all(
        not arm["text"] and gap in arm["label"]
        for arm, gap in zip(arms[len(order) :], case["gaps"], strict=True)
    )


def placements(runs):
    index = load(ROOT / "placement.json")["overrides"]
    result = {}
    for name, data in runs.items():
        key = name.partition("-")[2]
        if key not in ("focus", "probe", "challenge", "free") or name.startswith(("before-", "priorhold-")):
            continue
        cases = audit.spec(audit.SETS[key])["cases"]
        placed = {c["key"]: placement(c, data[c["key"]], index) for c in cases}
        result[name] = dict(
            checked=sum(b is not None for b in placed.values()),
            passed=sum(b is True for b in placed.values()),
            failures=[k for k, b in placed.items() if b is False],
        )
    return result


def diagnostics(runs, rows):
    """Keep answer completeness and direct placement separate. Never waive the latter."""
    stats, details = {}, {}
    for name, data in runs.items():
        group = name.partition("-")[2]
        if group == "stress":
            stats[name] = scratch(data)
        elif group == "repeat":
            stats[name] = repeated(data, rows)
        elif group in ("choice", "follow"):
            msgs = {item["key"]: item["messages"] for item in audit.batches()[group]}
            cases = [
                c | dict(messages=msgs[c["key"]]) for c in audit.spec("free")["cases"] if c["key"] in msgs
            ]
            result, by_key = score.score(cases, data, rows)
            # Compound recovery requires both a justified question and an actual comparison.
            result["resumed"] = []
            for case in cases:
                key = case["key"]
                first, second = data[key]
                expected = "ambiguous_document" if key == "F10" else "ambiguous_version"
                if (
                    first["decision"]["reason"] == expected
                    and not first["citations"]
                    and second["action"] == "refine"
                    and by_key[key]["passed"]
                    and len(second.get("breakdown", {}).get("items", [])) == 2
                ):
                    result["resumed"].append(key)
            stats[name] = result
            details[name] = by_key
        elif group in audit.SETS:
            cases = audit.spec(audit.SETS[group])["cases"]
            result, by_key = score.score(cases, data, rows)
            if group == "free":
                for channel in ("hits", "read", "vector", "keyword"):
                    ranks = []
                    for c in cases:
                        hits = data[c["key"]][0]["retrieval"].get(channel, [])
                        uid = c["unit_id"]
                        ranks.append(hits.index(uid) + 1 if uid in hits else 0)
                    result[channel] = {"seen": sum(r > 0 for r in ranks), "first": ranks.count(1)}
            if name in {"before-focus", "priorhold-probe"}:
                # The earlier API does not carry addressable comparison arms.
                result["alignment_checks"] = 0
                result["alignment_failed"] = None
                for item in by_key.values():
                    item["aligned"] = None
            stats[name] = result
            details[name] = by_key
    return stats, details


def verify_manifest(build):
    files = {
        p.name: sha(p.read_text(encoding="utf8"))
        for p in sorted(ROOT.iterdir())
        if p.suffix in {".json", ".jsonl"} and p.name != "manifest.json"
    }
    audit.emit("manifest.json", files, build)


def replay(*, build=False, pages=False, current=False):
    if not build:
        verify_manifest(False)
    runs, meta = audit.read_all(current)
    rows, material = audit.sources(runs, build=build, pages=pages)
    examples = audit.audit_examples(rows)
    diagnostics_by_run, items = diagnostics(runs, rows)
    proof_sets = {p["file_sha256"] for p in material.values()}
    proofs = dict(
        articles=len(material),
        files=len(proof_sets),
        formats=dict(Counter(p["format"] for p in material.values())),
        matches=dict(Counter(p["body_match"] for p in material.values())),
        spans=sum(len(p["excerpts"]) for p in material.values()),
    )
    report = dict(
        placements=placements(runs),
        regression=regression(runs, rows),
        results=diagnostics_by_run,
        sources=proofs,
        examples=examples,
        runs=meta,
        sessions=sum(b["sessions"] for b in meta.values()),
        turns=sum(b["turns"] for b in meta.values()),
        citations=sum(b["citations"] for b in meta.values()),
    )
    audit.emit("items.json", items, build)
    audit.emit("report.json", report, build)
    verify_manifest(build)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--verify", action="store_true")
    modes.add_argument("--build", action="store_true", help="Generate missing derived records once")
    parser.add_argument(
        "--current", action="store_true", help="Also require the tested Agent and browser assets"
    )
    parser.add_argument(
        "--pages", action="store_true", help="Recheck local source files, PDF text and page exceptions"
    )
    args = parser.parse_args()
    report = replay(build=args.build, current=args.current, pages=args.pages)
    for name, record in report["results"].items():
        print(name, record["passed"], "/", record["count"], "answers")
    print(
        "Verified",
        report["sessions"],
        "sessions,",
        report["turns"],
        "turns,",
        report["citations"],
        "citations",
    )
    print(json.dumps(report["sources"], ensure_ascii=False))
    print("Report SHA-256", fingerprint(report))


if __name__ == "__main__":
    main()
