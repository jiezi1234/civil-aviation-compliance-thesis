"""Replay and audit the fixed condition trials. No online calls or Agent decisions."""

from datetime import datetime
from pathlib import Path
import re

from . import condition_confirmation as final_test, condition_recheck as recheck
from . import condition_challenge as follow, condition_holdout as blind, condition_run as initial
from .link_regression import LOCK as TRANSPORT, check_health
from .originals import check_originals, read_rows
from .paired_data import parse
from .paired_run import calls
from .protocol import check, fingerprint, load, norm, save_new, sha
from .replay import ROW_FIELDS, audited_rows

ROOT = initial.REPORT
PREV = initial.PREVIOUS
RUNTIMES = {
    "before": load(PREV / "freeze.json")["runtime"]["after"],
    "after": "b6b14da8ba306917d6c3af8aa7cc899cb5d5b0daa1c046145d0e445f49d3f758",
    "release": "9cf76421b0a11786e45535c50bbea2136ed572df054260fa00c7f24f6a6515b3",
    "shipping": "490d14430cdd238a577c71039bd9a8aa625e9d991bf9ef2681738a4d50e7f709",
    "stable": "7ddcf6d7ff0b948f737c1ff05490aa5d8d2df6027c826c2aeb2021c236e24e97",
    "deployed": "cde09dc8f7e91c184ec06d29b9fe4e4cddf4b879064d422e521f81f775c9c505",
    "live": "9fde6bd069b3886adf541f6ee792747ac4e7d92da12d081c358a45ba4307c845",
    "patch": "0102ef214d90be3dd70256a45c9b11d03965cf896a568f3cce898acde7a55e30",
}
MAIN = ("regression", "complete", "controls", "legacy", "transfer")
BLOCKS = {
    "before": ("transfer", "complete", "challenge", "holdout", "confirmation"),
    "after": MAIN,
    "release": (*MAIN, "challenge"),
    "shipping": ("challenge", *MAIN),
    "stable": ("challenge", *MAIN, "holdout"),
    "deployed": ("holdout", "challenge", *MAIN),
    "live": ("holdout", "challenge", *MAIN, "confirmation"),
    "patch": ("conversations", "singles"),
}
RECHECK_LOCK = "b8c85ca79511bc0c5dcfca83cd2d6646223cdee97c678dfeb0679af4b4322cf4"
HELD_LOCKS = dict(
    live="615d69b552e84ba1978386f6483720e8580c733c539c440864ee4b7de214dcca",
    deployed="6b915ad04cf33700ba9dfe874975a153695a40c1c9d94a4e746cd302278e3a82",
    before="32f6ae08dda307bb72ba8cb32a824f6e9587b3401e66ec352ecbb5fe2b4ef83c",
    stable="5bf320517f0d90dc77d1abdbd5ace873bfe516dbdbf45176c0c34e87ec9a7eeb",
)
CONFIRM_LOCKS = dict(
    before="46dab7d3b8ea7025989a12e7f32e935416a4926013a6f83eb429a67e162462fe",
    live="60a2df2ef9736d71f209965625983711700a0b5887ab9b51e9e0fcac68f3a62d",
)
PATTERN = re.compile(r"caac-[a-z]+-[\d_]+:[\w.-]+:[a-f0-9]+:U\d+")


def verify_service():
    """Check the working version, then reconstruct the frozen probe's five file changes in memory."""
    from .scope_regression import source_hashes
    from .protocol import ROOT as PROJECT

    hashes = source_hashes()
    check(fingerprint(hashes) == RUNTIMES["patch"], "Use the pinned revision to compare code")
    changes = load(ROOT / "prepatch.json")
    check(
        fingerprint(changes) == "2b7dff790e8031946e4f3da0ead028c0d94940dd7dc06c83439932e22e3e3f6c",
        "Changed prepatch source differences",
    )
    for name, patch in changes.items():
        check(name in hashes, "Unknown service module")
        if patch is None:
            hashes.pop(name)
            continue
        lines = (PROJECT / "scripts/qa_dev" / name).read_text("utf8").splitlines(True)
        limit = len(lines)
        for start, end, old in reversed(patch):
            check(0 <= start <= end <= limit, "Misordered service file difference")
            lines[start:end] = old
            limit = start
        hashes[name] = sha("".join(lines))
    check(fingerprint(hashes) == RUNTIMES["live"], "Probe version not reproducible")


def definitions():
    previous, old, first = initial.subjects()
    second = load(ROOT / "fresh.json")
    third = load(ROOT / "holdout.json")
    check(fingerprint(second) == follow.FRESH and fingerprint(third) == blind.DIGEST, "Changed conditions")
    for spec, arm in ((second, "release"), (third, "stable")):
        check(
            spec["runtime"] == RUNTIMES[arm]
            and spec["protocol"] == sha((ROOT / "复验口径.md").read_text("utf8")),
            "Changed protocol",
        )
    subjects = {r["id"]: r for r in previous + first + second["task"] + third["task"]}
    confirm = final_test.fixed()
    check(
        confirm["runtime"] == RUNTIMES["live"]
        and confirm["previous"] == RUNTIMES["before"]
        and confirm["protocol"] == sha((ROOT / "定版补测口径.md").read_text("utf8")),
        "Changed final check",
    )
    subjects.update({r["id"]: r for r in confirm["task"]})
    subjects.update({"L" + r["id"][1:]: r for r in old if r["id"].startswith("C")})
    return subjects


def code_for(key):
    return (
        dict(S="C", F="C", O="T", K="T", X="T", I="H", J="H", Y="W", Z="W", E="B", V="B").get(key[0], key[0])
        + key[1:]
    )


def sequence(block):
    if block in BLOCKS["patch"]:
        return recheck.batches()[block]
    if block == "confirmation":
        return final_test.questions()
    if block == "holdout":
        return blind.questions()
    if block == "challenge":
        return follow.questions()
    return initial.tasks(block)


def verify_plan(arm, block, start, todo):
    check_health(start["health"], False)
    runtime = fingerprint(start["code"])
    check(runtime == RUNTIMES[arm], "Wrong service version")
    if block in BLOCKS["patch"]:
        batches = recheck.batches()
        check(
            arm == "patch"
            and start["locked"] == TRANSPORT
            and todo == batches[block]
            and recheck.lock(start["code"], batches) == RECHECK_LOCK,
            "Regression lock mismatch",
        )
        return 450
    if block == "confirmation":
        check(
            todo == final_test.questions()
            and start["locked"] == TRANSPORT
            and final_test.lock(start["code"]) == CONFIRM_LOCKS[arm],
            "Changed frozen confirmation",
        )
        return 9 * sum(len(r["messages"]) for r in todo)
    if block == "holdout":
        # link_regression also includes its historical transport identifier.
        # The actual lock here binds this trial's own cases, code and driver.
        lock = fingerprint([blind.DIGEST, todo, start["code"], Path(blind.__file__).read_text("utf8")])
        check(start["locked"] == TRANSPORT and lock == HELD_LOCKS[arm], "Final trial lock changed")
        return 9 * sum(len(r["messages"]) for r in todo)
    driver = initial if block != "challenge" else follow
    limit = initial.LIMITS[block] if driver == initial else follow.BUDGET
    plan = dict(
        block=block,
        questions=fingerprint(todo),
        runtime=runtime,
        limit=limit,
        driver=fingerprint(Path(driver.__file__).read_text("utf8")),
    )
    check(plan == start["plan"], "Question, driver, program or budget changed")
    return limit


def read_block(arm, block, latest):
    path = ROOT / f"{arm}-{block}.jsonl"
    log = parse(path.read_text("utf8"))
    first, last = log[0], log[-1]
    todo = sequence(block)
    check(
        first["kind"] == "start" and last["kind"] == "end" and last["sessions"] == len(todo),
        "Block incomplete",
    )
    limit = verify_plan(arm, block, first, todo)
    stamp = datetime.fromisoformat(first["started"])
    if latest:
        check(stamp >= latest, "Changed session order")
    if block in {"transfer", "challenge", "holdout", "confirmation"}:
        spec = "fresh" if block == "challenge" else block
        check(stamp >= datetime.fromisoformat(load(ROOT / (spec + ".json"))["locked"]), "Questions not fixed")
    used = 0
    result = {}
    for task, item in zip(todo, log[1:-1], strict=True):
        key = task["key"]
        check(
            item["key"] == key
            and key not in result
            and len(item["turns"]) == len(task["messages"])
            and item.get("request", item.get("request_sha256")) == fingerprint(task),
            "Session mismatch",
        )
        result[key] = item["turns"]
        for turn in item["turns"]:
            check(turn["history_ok"] and turn["ms"] >= 0, "Timing or history mismatch")
            used += calls(turn)
            for event in turn["runtime"].get("tools", []):
                if "candidate_ids" in event:
                    check(
                        event["candidate_ids"] == turn["retrieval"].get("hits", [])[:5], "Read trace changed"
                    )
        now = datetime.fromisoformat(item["ended"])
        check(stamp <= now, "Non-monotonic record")
        stamp = now
    finish = datetime.fromisoformat(last["finished"])
    check(finish >= stamp and last["calls"] == used <= limit, "Stage count drift")
    return (
        result,
        finish,
        dict(
            arm=arm,
            block=block,
            sessions=len(todo),
            stages=used,
            turns=sum(map(len, result.values())),
            started=first["started"],
            ended=last["finished"],
        ),
    )


def read_all():
    records = {}
    runs = []
    for arm, parts in BLOCKS.items():
        records[arm] = {}
        last = None
        for part in parts:
            items, last, log = read_block(arm, part, last)
            check(not records[arm].keys() & items.keys(), "Repeated scenario")
            records[arm].update(items)
            runs.append(log)
    return records, runs


def references(subjects, records):
    refs = []
    for k in set().union(*(items.keys() for items in records.values())):
        case = subjects[code_for(k)]
        if "digest" in case:
            refs.append(dict(unit_id=case["unit_id"], body_sha256=case["digest"]))
        else:
            refs.extend(case["sources"])
            if "alternative" in case:
                refs.append(case["alternative"])
    return refs


def selected_ids(subjects, records):
    refs = references(subjects, records)
    turns = {a + "/" + k: ts for a, items in records.items() for k, ts in items.items()}
    ids = {r["unit_id"] for r in refs}
    ids.update(c["unit_id"] for ts in turns.values() for t in ts for c in t["citations"])
    ids.update(
        p["unit"]
        for ts in turns.values()
        for t in ts
        for p in (t.get("clarification") or {}).get("proofs", [])
    )
    return ids, refs, turns


def check_files(raw, turns):
    """Verify PDFs and HTML as before. One legacy Word document also occurs as a wrong-file hit."""
    docs = {u for u, row in raw.items() if row["path"].lower().endswith(".doc")}
    pages = check_originals({u: r for u, r in raw.items() if u not in docs}, turns)
    if not docs:
        return pages
    from .originals import original, file_sha
    from olefile import OleFileIO

    for uid in docs:
        row = raw[uid]
        path = original(row)
        check(file_sha(path) == row["file_sha256"], "Changed Word source")
        # Only accept this archive's single, contiguous, uncompressed UTF-16 text region.
        # An arbitrary .doc can have a piece table and requires a full text reader.
        with OleFileIO(path) as doc:
            data = doc.openstream("WordDocument").read()
        start, end = (int.from_bytes(data[i : i + 4], "little") for i in (24, 28))
        check(data[:2] == b"\xec\xa5" and 0 < start < end <= len(data), "Unexpected Word text region")
        text = norm(data[start:end].decode("utf-16-le"))
        body = norm(row["body_text"])
        check(body and text.count(body) == 1, "Recheck Word evidence")
        spans = sorted(
            {
                (c["start"], c["end"], c["focus"])
                for group in turns.values()
                for t in group
                for c in t["citations"]
                if c["unit_id"] == uid
            }
        )
        check(all(norm(s) in body for _, _, s in spans), "Unknown Word quote")
        pages[uid] = dict(
            title=row["title"],
            label=row["label"],
            source=row["url"],
            page=row["page_start"],
            end_page=row["page_end"],
            format="doc",
            file_verified=True,
            file_sha256=row["file_sha256"],
            body_sha256=row["body_sha256"],
            flags=row["flags"],
            body_match="normalized",
            region=[start, end],
            excerpts=[dict(start=i, end=j, digest=sha(s), match="normalized") for i, j, s in spans],
        )
    return pages


def sources(subjects, records, *, pages=False, save=False):
    ids, refs, turns = selected_ids(subjects, records)
    if save or pages:
        raw = read_rows(ids)
        rows = {u: {k: r[k] for k in ROW_FIELDS} for u, r in raw.items()}
        originals = check_files(raw, turns)
        if save:
            save_new(ROOT / "articles.json", rows)
            save_new(ROOT / "originals.json", originals)
        else:
            check(
                rows == load(ROOT / "articles.json") and originals == load(ROOT / "originals.json"),
                "Page drift",
            )
    else:
        rows = load(ROOT / "articles.json")
        originals = load(ROOT / "originals.json")
    audited_rows(rows, refs, ids)
    check(set(originals) == ids, "Missing original")
    for u, item in originals.items():
        row = rows[u]
        check(
            item["file_verified"]
            and item["file_sha256"] == row["file_sha256"]
            and item["source"] == row["url"]
            and item["body_sha256"] == row["body_sha256"],
            "File mismatch",
        )
        for span in item["excerpts"]:
            check(sha(row["body_text"][span["start"] : span["end"]]) == span["digest"], "Excerpt mismatch")
    return rows, originals


def check_first_runs(subjects, runs, notes, rows):
    # The last probe was registered only after the first 1,072 assessments.
    # Both the initial trials and the extra probe are frozen before the post-study fixes.
    def preceding(all_records):
        return {a: s for a, s in all_records.items() if a != "patch"}

    runs, notes = preceding(runs), preceding(notes)
    study_ids = selected_ids(subjects, runs)[0]
    check(
        fingerprint(notes) == "4c3e4a63c2b1fa0bf56dd8a350200bc14fcc9e75808ade6a293f45a985304f29"
        and fingerprint({u: rows[u] for u in study_ids})
        == "37db929463cfeea158e2fb411735c3595c31d0ec66b9d8b152cd7bc0da26059e",
        "Earlier review or sources changed",
    )

    def earlier(records):
        return {arm: {k: v for k, v in group.items() if k[0] not in "BEV"} for arm, group in records.items()}

    frozen = final_test.fixed()
    ids = selected_ids(subjects, earlier(runs))[0]
    check(
        fingerprint(earlier(notes)) == frozen["prior_review"]
        and fingerprint({u: rows[u] for u in ids}) == frozen["prior_articles"],
        "Earlier review or sources changed",
    )


def page_notes(rows, pages, *, verify=False):
    """Check the reviewed glyphs against the article body and optionally the full original file."""
    affected = sorted(u for u, p in pages.items() if p["body_match"] != "normalized")
    notes = load(ROOT / "page-notes.json")
    check(set(affected) == set(notes), "Missing visual check")
    if verify:
        from .originals import page_text
        from .paired_originals import differences

        raw = read_rows(set(affected))
    for idx, u in enumerate(affected, 1):
        row, item = rows[u], notes[u]
        check(
            item["figure"] == idx
            and item["body"] == row["body_sha256"]
            and re.fullmatch("[a-f0-9]{64}", item["page_text"])
            and item["diffs"]
            and item["note"],
            "Unattributed original-page difference",
        )
        body = norm(row["body_text"])
        for i, a, b in item["diffs"]:
            comma = (a, b) == (",", "9") and 0 <= i < len(body) and body[i] == ","
            header = (
                not a
                and 0 < i < len(body)
                and (re.fullmatch(r"[-—]?\d+[-—]?", b) or b == "6" + norm(row["title"]))
            )
            check(comma or header, "Other page difference requires review")
        if verify:
            text = page_text(raw[u])
            check(
                sha(norm(text)) == item["page_text"]
                and [list(d) for d in differences(row["body_text"], text)] == item["diffs"],
                "New PDF difference",
            )
    return dict(
        reviewed=len(affected),
        commas=sum(bool(d[1]) for r in notes.values() for d in r["diffs"]),
        breaks=sum(not d[1] for r in notes.values() for d in r["diffs"]),
    )


def audit_proof(turn, rows, previous=None):
    pending = turn.get("clarification") or {}
    proofs = pending.get("proofs", [])
    if not proofs:
        return
    check(
        turn["decision"]["action"] == "clarify"
        and pending["question"] == turn["answer"]
        and not turn["citations"],
        "Invalid prompt",
    )
    check(
        2 <= len(proofs) <= 6
        and (not pending["options"] if pending.get("measure") else len(proofs) == len(pending["options"])),
        "Missing alternatives",
    )
    read = turn["retrieval"].get("read", [])
    if not read and previous:
        # A local reminder can repeat the immediately preceding verified prompt,
        # but cannot change the options, source version or proof offsets.
        check(turn["action"] == "refine" and previous.get("clarification") == pending, "Unbound reminder")
        read = previous["retrieval"].get("read", [])
    for proof in proofs:
        uid = proof["unit"]
        row = rows[uid]
        check(
            uid in read
            and proof["body"] == row["body_sha256"]
            and row["doc_version_id"] == pending["version"],
            "Wrong condition source",
        )
        for a, b in (proof["when"], proof["then"]):
            check(0 <= a < b <= len(row["body_text"]), "Invalid branch offsets")


def exposure():
    """Independence is checked on units, never claimed for all files or topics."""
    prior = set()
    for name in [
        "after.jsonl",
        "before.jsonl",
        "drill-before.jsonl",
        "drill-after.jsonl",
        "cases.json",
        "extra.json",
        "review.json",
        "articles.json",
        "graph.json",
    ]:
        prior.update(PATTERN.findall((PREV / name).read_text("utf8")))
    seen = set()
    info = {}
    for filename in ("transfer", "fresh", "holdout", "confirmation"):
        spec = load(ROOT / (filename + ".json"))
        stamp = datetime.fromisoformat(spec["locked"])
        ids = {x["unit_id"] for x in spec["task"]}
        touched = set()
        for path in ROOT.glob("*.jsonl"):
            records = parse(path.read_text("utf8"))
            if datetime.fromisoformat(records[-1]["finished"]) < stamp:
                touched.update(PATTERN.findall(path.read_text("utf8")))
        if filename == "confirmation":
            previously_used = {
                r["doc_version_id"] for r in load(ROOT / "articles.json").values() if r["unit_id"] in seen
            }
            check(
                not any(u.rsplit(":U", 1)[0] in previously_used for u in ids), "Repeated target file version"
            )
            for path in initial.ARCHIVE.glob("*.json*"):
                touched.update(PATTERN.findall(path.read_text("utf8")))
        check(len(ids) == 8 and not ids & (seen | prior | touched), "Previously observed target")
        seen.update(ids)
        info[filename] = dict(
            locked=spec["locked"], targets=len(ids), previous_ids=len(seen | prior | touched) - 8
        )
    return info
