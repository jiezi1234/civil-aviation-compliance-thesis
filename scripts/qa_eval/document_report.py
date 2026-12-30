"""Score complete conversations, exact publication identity, evidence offsets and previous regressions."""

import argparse
from collections import Counter
from datetime import datetime

from . import condition_audit as old
from . import condition_report as previous
from . import document_audit as audit
from . import document_transfer as transfer
from .protocol import check, fingerprint, load, norm
from .scope_regression import source_hashes

ROOT = audit.ROOT


def complete(spec, index, turn, rows):
    """Score against the requested stage, not whichever stage the Agent reached."""
    need = spec["expect"][index]
    targets = set(spec["targets"])
    if index == 1 and "turn2_target" in spec:
        targets = {spec["turn2_target"]}
    reason = turn["decision"]["reason"]
    citations = turn["citations"]
    ids = {c["unit_id"] for c in citations}
    p = turn.get("clarification") or {}
    options = p.get("options", [])
    blocked = not citations and not turn.get("paths") and not turn.get("candidate_only")
    pending = blocked and turn["status"] == "clarify" and p.get("question") == turn["answer"]
    if need == "document":
        return pending and reason == "ambiguous_document" and p.get("slot") == "document"
    if need == "related":
        return (
            pending
            and p.get("slot") == "document"
            and "修改决定" in turn["answer"]
            and any("修改《" in v for v in options)
        )
    if need == "version":
        return (
            pending
            and reason == "ambiguous_version"
            and p.get("slot") == "version"
            and len(set(options)) == len(options) >= 2
            and all(any(code in item for item in options) for code in spec["options"])
        )
    if need == "business":
        return (
            pending
            and reason == "missing_scope"
            and p.get("slot") in ("phase", "event", "location", "subject", "operation")
            and bool({v["unit"] for v in p.get("proofs", [])} & targets)
        )
    if need == "separate":
        return (
            blocked
            and turn["status"] == "clarify"
            and ("分开" in turn["answer"] or "先核对" in turn["answer"])
        )
    refusals = {
        "unavailable": {"version_not_found", "document_not_found"},
        "mismatch": {"conflicting_identity"},
        "conflict": {"conflicting_sources"},
        "validity": {"unverified_version"},
        "unknown": {"unresolved_scope", "unverified_version"},
    }
    if need in refusals:
        return blocked and turn["status"] == "empty" and reason in refusals[need]
    check(need in {"path", "evidence", "new", "original"}, "Unknown expectation")
    if not (
        turn["status"] == "source_only"
        and turn["decision"]["action"] == "answer"
        and citations
        and ids <= targets
        and not turn["decision"]["partial"]
        and not turn.get("candidate_only")
    ):
        return False
    if need == "path":
        return ids == targets and any(
            [edge["src"], edge["dst"]] == spec["targets"]
            and edge["relation"] == "REFERS_TO"
            and {v[0] for v in edge["spans"]} >= targets
            for path in turn["paths"]
            for edge in path
        )
    if need == "evidence":
        return bool(spec["required"]) and all(
            norm(word) in norm(turn["answer"]) and any(norm(word) in norm(c["focus"]) for c in citations)
            for word in spec["required"]
        )
    if need == "new" and turn["action"] != "new":
        return False
    return len(citations) == 1 and citations[0]["focus"] == rows[citations[0]["unit_id"]]["body_text"]


def evaluate(cases, runs, rows):
    check(set(cases) == set(runs), "Session IDs changed")
    return {
        key: [
            dict(
                ok=complete(cases[key], i, t, rows),
                need=cases[key]["expect"][i],
                reason=t["decision"]["reason"],
                citations=[c["unit_id"] for c in t["citations"]],
            )
            for i, t in enumerate(turns)
        ]
        for key, turns in runs.items()
    }


def passed(scores):
    return {key for key, results in scores.items() if all(r["ok"] for r in results)}


def summary(scores):
    def group(keys):
        return [sum(key in successful for key in keys), len(keys)]

    successful = passed(scores)
    steps = [t for ts in scores.values() for t in ts]
    return dict(
        sessions=group(scores),
        turns=[sum(t["ok"] for t in steps), len(steps)],
        failures=sorted(set(scores) - successful),
        groups={
            letter: group([k for k in scores if k.startswith(letter)])
            for letter in sorted({k[0] for k in scores})
        },
        steps={
            name: [sum(t["ok"] for t in steps if t["need"] == name), sum(t["need"] == name for t in steps)]
            for name in sorted({t["need"] for t in steps})
        },
    )


def regression(rows, ledger):
    current = {}
    prior = {}
    for block in ("conversations", "singles"):
        name = "release-" + block
        seen, ledger[name] = audit.read(name)
        current.update(seen)
        previous_records, _, _ = old.read_block("patch", block, None)
        prior.update(previous_records)
    check(len(prior) == 161 and set(prior) == set(current), "Incomplete regression")
    conditions = old.definitions()
    known = load(old.ROOT / "articles.json") | rows
    audit.audit_citations(current, known)

    def assess(sessions):
        results = {}
        for k, ts in sessions.items():
            attempts = [
                previous.evaluate(conditions[old.code_for(k)], k, i, t, known, ts[i - 2] if i > 1 else None)
                for i, t in enumerate(ts, 1)
            ]
            check(all(item["integrity"] for item in attempts), "Regression failed an integrity check")
            results[k] = all(item["automation"] for item in attempts)
        return results

    before = assess(prior)
    reviews = load(old.ROOT / "review.json")["patch"]
    check(before == {k: all(v["accept"] for v in ts) for k, ts in reviews.items()}, "Prior scores changed")
    after = assess(current)
    return dict(
        total=len(prior),
        before=sum(before.values()),
        after=sum(after.values()),
        improved=sorted(k for k in prior if not before[k] and after[k]),
        regressions=sorted(k for k in prior if before[k] and not after[k]),
        remaining={k: [t["decision"]["reason"] for t in current[k]] for k in sorted(prior) if not after[k]},
        errors=sum(t["decision"]["action"] == "error" for ts in current.values() for t in ts),
    )


def replay(*, build=False, pages=False, current=False, catalog=False):
    runs, ledger = {}, {}
    for name in audit.LOCKS:
        runs[name], ledger[name] = audit.read(name)
    rows, originals = audit.sources(runs, pages=pages, build=build)
    audit.audit_examples(rows)
    scores = {k: evaluate(audit.fixed_cases(k.endswith("-probe")), v, rows) for k, v in runs.items()}
    previous_round = regression(rows, ledger)
    for a, b in zip(list(ledger), list(ledger)[1:]):
        check(
            datetime.fromisoformat(ledger[a]["finished"]) <= datetime.fromisoformat(ledger[b]["started"]),
            "Test ordering changed",
        )
    if current:
        check(fingerprint(source_hashes()) == transfer.fixed()["runtime"], "Current QA runtime differs")
    if catalog:
        from qa_dev.cross_route import active_catalog
        from .document_catalog import scan

        check(scan(active_catalog().rows) == load(ROOT / "catalog.json"), "Development catalog changed")
    result = dict(
        groups={k: summary(s) for k, s in scores.items()},
        regression=previous_round,
        originals=len(rows),
        pages=dict(Counter(p["body_match"] for p in originals.values())),
        excerpts=dict(Counter(x["match"] for p in originals.values() for x in p["excerpts"])),
        ledger=ledger,
        catalog=load(ROOT / "catalog.json")["stats"],
    )
    audit.save_or_verify("results.json", scores, build)
    audit.save_or_verify("report.json", result, build)
    manifest = {
        path.name: fingerprint(load(path)) if path.suffix == ".json" else fingerprint(path.read_text("utf8"))
        for path in sorted(ROOT.iterdir())
        if path.name != "manifest.json" and path.suffix in (".json", ".jsonl")
    }
    audit.save_or_verify("manifest.json", manifest, build)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--build", action="store_true")
    parser.add_argument(
        "--pages", action="store_true", help="Recheck local archived PDF, HTML and Word files"
    )
    parser.add_argument(
        "--current", action="store_true", help="Also verify the running revision's QA source files"
    )
    parser.add_argument(
        "--catalog", action="store_true", help="Run the full address sweep on the development server"
    )
    args = parser.parse_args()
    data = replay(build=args.build, pages=args.pages, current=args.current, catalog=args.catalog)
    for key, result in data["groups"].items():
        print(key, result["sessions"], result["turns"], "missed", result["failures"])
    print("regression", data["regression"])
    print("verified", data["originals"], data["pages"], data["excerpts"])


if __name__ == "__main__":
    main()
