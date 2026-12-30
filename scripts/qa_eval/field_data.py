"""Local readback of the third study. Verify order, isolation, blind messages, sources and annotations."""

from collections import Counter
from datetime import datetime

from .field_protocol import ARMS, ORDER, REPORT, WORK, experiment, fixed, instruments
from .field_run import filename
from .field_score import card, inspect_turn, score
from .paired_data import parse
from .paired_run import calls
from .protocol import check, fingerprint, load, save_new, sha
from .replay import ROW_FIELDS, audited_rows

REGISTERED = "e367d97a26caad342315cfe49a361b88e8d026140bd6d40566eb854b84e38151"


def protocol():
    cfg = fixed()
    lock = load(REPORT / "lock.json")
    cases = load(REPORT / "cases.json")
    plan, parts = experiment(cases, cfg)
    check(
        fingerprint(lock) == REGISTERED
        and lock["instruments"] == instruments()
        and lock["order"] == [list(p) for p in ORDER]
        and lock["freeze"] == fingerprint(cfg)
        and lock["cases"] == fingerprint(cases)
        and lock["blind"] == fingerprint(parts)
        and parts == load(REPORT / "blind.json")
        and lock["isolation"] == fingerprint(load(REPORT / "isolation.json"))
        and lock["inventory"] == fingerprint(load(REPORT / "prior.json")),
        "Preregistration mismatch",
    )
    check(
        datetime.fromisoformat(cfg["frozen"]) < datetime.fromisoformat(lock["registered"]),
        "Protocol chronology",
    )
    return cfg, lock, plan, parts


def verify_current():
    from .field_lock import audit, development

    cfg, lock, _, _ = protocol()
    manifest, info, parts = audit(load(REPORT / "cases.json"), development())
    check(
        fingerprint(info) == lock["isolation"]
        and fingerprint(manifest) == lock["inventory"]
        and fingerprint(parts) == lock["blind"]
        and cfg == fixed(),
        "Isolation changed",
    )


def check_block(log, arm, part, tasks, cfg, stamp):
    head, end = log[0], log[-1]
    check(
        head["kind"] == "start"
        and head["lock"] == REGISTERED
        and head["arm"] == arm
        and head["part"] == part
        and head["health"] == cfg["runtime"]
        and head["requests"] == fingerprint(tasks)
        and head["code"] == fingerprint(cfg["code"][arm])
        and head["commit"] == cfg["commits"][arm],
        "Wrong block binding",
    )
    start = datetime.fromisoformat(head["started"])
    check(stamp <= start, "Unexpected block order")
    previous = start
    data = {}
    for task, entry in zip(tasks, log[1:-1], strict=True):
        key = task["key"]
        check(
            key == entry["key"]
            and key not in data
            and entry["request_sha256"] == fingerprint(task)
            and len(task["messages"]) == len(entry["turns"]),
            "Repeated, omitted or reordered session",
        )
        data[key] = entry["turns"]
        for turn in data[key]:
            check(turn["ms"] >= 0 and type(turn["history_ok"]) is bool, "Request timing / history")
            for tool in turn["runtime"].get("tools", []):
                if "candidate_ids" in tool:
                    check(tool["candidate_ids"] == turn["retrieval"].get("hits", [])[:5], "Tool trace drift")
        ended = datetime.fromisoformat(entry["ended"])
        check(previous <= ended, "Session clock")
        previous = ended
    stop = datetime.fromisoformat(end["finished"])
    check(
        previous <= stop
        and end["kind"] == "end"
        and end["sessions"] == len(tasks)
        and end["calls"] == sum(calls(t) for ts in data.values() for t in ts),
        "Unclosed or miscounted block",
    )
    return data, stop


def read_runs(*, collect=False, partial=False):
    cfg, lock, plan, parts = protocol()
    stamp = datetime.fromisoformat(lock["registered"])
    raw = {a: [] for a in ARMS}
    calls_used = Counter()
    runs = {a: {} for a in ARMS}
    times = []
    if not collect:
        check(not partial, "Partial replay is private")
        merged = {a: parse((REPORT / (a + ".jsonl")).read_text("utf8")) for a in ARMS}
    for a, p in ORDER:
        if collect:
            f = filename(WORK / "runs", a, p)
            if partial and not f.is_file():
                break
            text = f.read_text("utf8")
            log = parse(text)
            raw[a].append(text)
        else:
            n = len(parts[p]) + 2
            log, merged[a] = merged[a][:n], merged[a][n:]
        received, stamp = check_block(log, a, p, parts[p], cfg, stamp)
        check(not set(received) & runs[a].keys(), "Duplicate session across blocks")
        runs[a].update(received)
        calls_used[a] += log[-1]["calls"]
        times.append(dict(arm=a, part=p, started=log[0]["started"], **log[-1]))
        check(calls_used[a] <= cfg["budget"], "Call budget exceeded")
    if not partial:
        check(all(runs[a].keys() == plan.keys() for a in ARMS), "Session omitted")
        if collect:
            for a, files in raw.items():
                f = REPORT / (a + ".jsonl")
                if not f.exists():
                    with f.open("x", encoding="utf8", newline="\n") as stream:
                        stream.write("".join(files))
                check(f.read_text("utf8") == "".join(files), "Merged stream changed")
        else:
            check(not any(merged.values()), "Extra records")
    return plan, runs, times


def materials(plan, runs):
    ids = {u for ts in plan.values() for t in ts for g in t["goal"] for u in g["accepted"]}
    sessions = {a + k: ts for a, x in runs.items() for k, ts in x.items()}
    refs = []
    for ts in sessions.values():
        for t in ts:
            refs.extend(t["citations"])
            ids.update(c["unit_id"] for c in t["citations"])
            ids.update(p["unit"] for p in (t.get("clarification") or {}).get("proofs", []))
            ids.update(s[0] for path in t["paths"] for e in path for s in e["spans"])
    return ids, sessions, refs


def save_verify(name, data, build):
    path = REPORT / name
    if build and not path.exists():
        save_new(path, data)
    check(data == load(path), "Derived file differs: " + name)


def sources(plan, runs, *, build=False, pages=False):
    ids, sessions, refs = materials(plan, runs)
    raw = None
    if build or pages:
        from .document_audit import pages_for
        from .originals import read_rows

        raw = read_rows(ids)
        fields = (*ROW_FIELDS, "catalog_code", "publication_url")
        save_verify("articles.json", {u: {k: r[k] for k in fields} for u, r in raw.items()}, build)
        save_verify("originals.json", pages_for(raw, sessions), build)
    rows = audited_rows(load(REPORT / "articles.json"), refs, ids)
    originals = load(REPORT / "originals.json")
    check(set(originals) == ids, "Originals incomplete")
    expected = {u: set() for u in ids}
    for c in refs:
        expected[c["unit_id"]].add((c["start"], c["end"], sha(c["focus"])))
    for u, p in originals.items():
        check(
            p["file_verified"]
            and all(p[k] == rows[u][k] for k in ("body_sha256", "file_sha256"))
            and expected[u] == {(e["start"], e["end"], e["digest"]) for e in p["excerpts"]},
            "Wrong original witness",
        )
    return rows, originals, raw


def cards(plan, runs):
    """Hide implementation and order when reading. Share a verdict only for identical visible conversations."""
    pile = {}
    for one in runs.values():
        for k, turns in one.items():
            for n in range(len(turns)):
                row = card(plan[k], turns, n)
                pile[fingerprint(row)] = row
    return dict(sorted(pile.items()))


def evaluate(plan, runs, rows, reviews):
    pile = cards(plan, runs)
    check(pile.keys() == reviews.keys(), "Incomplete or unrelated semantic grading")
    result = {a: {} for a in runs}
    for arm, records in runs.items():
        for key, ts in records.items():
            result[arm][key] = judgments = []
            for n, t in enumerate(ts):
                message = [e["message"] for e in plan[key][: n + 1]]
                observed = inspect_turn(plan[key][n], t, rows, ts[:n], message)
                token = fingerprint(card(plan[key], ts, n))
                judgments.append(score(t, observed, reviews[token]) | {"card": token})
    return result
