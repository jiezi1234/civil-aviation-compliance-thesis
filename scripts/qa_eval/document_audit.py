"""Independent replay of document-lookup trials. No calls to the Agent or model services."""

from datetime import datetime
import re

from . import condition_audit as previous
from . import document_run as main, document_transfer as transfer
from .judge import verify_citation
from .link_regression import LOCK as TRANSPORT, check_health
from .originals import file_sha, original, read_rows
from .paired_data import parse
from .paired_run import calls
from .protocol import check, fingerprint, load, norm, save_new, sha
from .replay import ROW_FIELDS

ROOT = main.REPORT
LOCKS = {
    "before": "c9c41dc36db5059e635b2c26fe27a58e37d078c52d3a4bdeb0935cf70464b0d5",
    "trial": "457e51b66b2db6ba4243528cb40e1263da95eb85c4134beb9fd6ba35bdafe28c",
    "release": "665cfdf636f54c3aba0663a622c9c4f8ae6b35945c1e048f02af580c2624c5df",
    "before-probe": "652925ddccf03da45a4b0aae8d78fae04ab11d2da5b36e2508ae6ca175cd9cc8",
    "release-probe": "4786288e80d3ff6d0f966581c85e9aa4ba91186f5d5d933875364daac47cdea1",
}


def read(name):
    records = parse((ROOT / (name + ".jsonl")).read_text("utf8"))
    first, last = records[0], records[-1]
    code = first["code"]
    arm, _, batch = name.partition("-")
    if not batch:
        todo = main.questions()
        lock = main.lock(code, todo)
        spec = main.fixed()
        target = name
    else:
        tasks = transfer.batches(arm == "release")
        todo = tasks[batch]
        lock = transfer.lock(code, tasks)
        spec = transfer.fixed()
        target = arm + "-probe"
    check(lock == LOCKS[target] and first["locked"] == TRANSPORT, "Runtime or inputs changed")
    if arm in ("before", "release"):
        check(
            fingerprint(code) == transfer.fixed()["previous" if arm == "before" else "runtime"], "Wrong arm"
        )
    check_health(first["health"], False)
    check(first["kind"] == "start" and last["kind"] == "end" and not first["baseline"], "Invalid framing")
    stamp = datetime.fromisoformat(first["started"])
    check(stamp >= datetime.fromisoformat(spec["created"]), "Not registered before use")
    sessions = {}
    used = 0
    for task, item in zip(todo, records[1:-1], strict=True):
        key = item["key"]
        turns = item["turns"]
        check(
            key == task["key"]
            and key not in sessions
            and item["request_sha256"] == fingerprint(task)
            and len(turns) == len(task["messages"]),
            "Conversation changed",
        )
        for t in turns:
            check(t["history_ok"] and t["ms"] >= 0, "Missing history")
            used += calls(t)
        end = datetime.fromisoformat(item["ended"])
        check(end >= stamp, "Out-of-order history")
        stamp = end
        sessions[key] = turns
    check(
        last["sessions"] == len(sessions)
        and last["calls"] == used <= 450
        and datetime.fromisoformat(last["finished"]) >= stamp,
        "Incomplete test batch",
    )
    return sessions, dict(
        code=fingerprint(code),
        lock=lock,
        digest=fingerprint(records),
        started=first["started"],
        finished=last["finished"],
        sessions=len(sessions),
        turns=sum(map(len, sessions.values())),
        calls=used,
        citations=sum(len(t["citations"]) for ts in sessions.values() for t in ts),
    )


def fixed_cases(probe=False):
    spec = (transfer if probe else main).fixed()
    return {r["key"]: r for r in spec["cases"]}


def materials(runs):
    cases = fixed_cases() | fixed_cases(True)
    units = {u for case in cases.values() for u in case["targets"]}
    units.update(c["turn2_target"] for c in cases.values() if "turn2_target" in c)
    for ids in load(ROOT / "catalog.json")["conflicts"].values():
        units.update(ids)
    turns = {f"{arm}/{k}": ts for arm, data in runs.items() for k, ts in data.items()}
    units.update(c["unit_id"] for ts in turns.values() for t in ts for c in t["citations"])
    units.update(
        p["unit"]
        for ts in turns.values()
        for t in ts
        for p in (t.get("clarification") or {}).get("proofs", [])
    )
    return units, turns


def word_span(row):
    """Find one contiguous, strictly decodable article in an archived Word 97 stream.

    This is a byte witness, not a generic Word piece-table decoder. Reject a missing or ambiguous match.
    """
    from olefile import OleFileIO

    path = original(row)
    check(file_sha(path) == row["file_sha256"], "Word original changed")
    with OleFileIO(path) as doc:
        raw = doc.openstream("WordDocument").read()
    start, end = [int.from_bytes(raw[i : i + 4], "little") for i in (24, 28)]
    check(raw[:2] == b"\xec\xa5" and 0 < start < end <= len(raw), "Unexpected Word stream")
    body = norm(row["body_text"])
    key = row["label"].encode("utf-16-le")
    matches = []
    for pos in re.finditer(re.escape(key), raw[start:end]):
        lo = start + pos.start()
        for hi in range(lo + len(key), min(end, lo + 4 * len(body)) + 1, 2):
            try:
                text = norm(raw[lo:hi].decode("utf-16-le"))
            except UnicodeDecodeError:
                break
            if text == body:
                matches.append([lo, hi])
                break
            if not body.startswith(text):
                break
    check(len(matches) == 1, "Could not uniquely verify Word article")
    return matches[0]


def pages_for(raw, turns):
    from .originals import check_originals

    docs = {u for u, row in raw.items() if row["path"].lower().endswith(".doc")}
    pages = check_originals({u: r for u, r in raw.items() if u not in docs}, turns)
    for uid in docs:
        row = raw[uid]
        pages[uid] = dict(
            file_sha256=row["file_sha256"],
            body_sha256=row["body_sha256"],
            source=row["url"],
            format="doc",
            file_verified=True,
            body_match="normalized",
            byte_range=word_span(row),
            excerpts=[
                dict(start=a, end=b, digest=sha(s), match="normalized")
                for a, b, s in sorted(
                    {
                        (c["start"], c["end"], c["focus"])
                        for ts in turns.values()
                        for t in ts
                        for c in t["citations"]
                        if c["unit_id"] == uid
                    }
                )
            ],
        )
    return pages


def audit_notes(pages, rows, raw):
    notes = load(ROOT / "page-notes.json")
    affected = sorted(u for u, p in pages.items() if p["body_match"] != "normalized")
    check(set(notes) == set(affected), "Visual review no longer covers the observed differences")
    if raw:
        from .originals import page_text
        from .paired_originals import differences
    for i, u in enumerate(affected, 1):
        note = notes[u]
        check(
            note["figure"] == i and note["body"] == rows[u]["body_sha256"] and note["diffs"] and note["note"],
            "Missing visual record",
        )
        if raw:
            text = page_text(raw[u])
            check(
                sha(norm(text)) == note["page_text"]
                and note["diffs"] == [list(z) for z in differences(rows[u]["body_text"], text)],
                "New glyph differences",
            )


def save_or_verify(file, data, build):
    path = ROOT / file
    if build and not path.exists():
        save_new(path, data)
    check(load(path) == data, "Artifact changed: " + file)


def audit_citations(sessions, rows):
    for turns in sessions.values():
        last = None
        for turn in turns:
            for c in turn["citations"]:
                check(verify_citation(c, turn, rows[c["unit_id"]]), "Citation or original changed")
            for path in turn["paths"]:
                for edge in path:
                    for uid, lo, hi, quote in edge.get("spans", []):
                        check(
                            0 <= lo < hi <= len(rows[uid]["body_text"])
                            and rows[uid]["body_text"][lo:hi] == quote,
                            "Invalid graph span",
                        )
            previous.audit_proof(turn, rows, last)
            last = turn


def sources(runs, *, pages=False, build=False):
    ids, turns = materials(runs)
    raw = None
    if pages or build:
        raw = read_rows(ids)
        fields = (*ROW_FIELDS, "catalog_code", "publication_url")
        save_or_verify("articles.json", {u: {k: r[k] for k in fields} for u, r in raw.items()}, build)
        save_or_verify("originals.json", pages_for(raw, turns), build)
    rows = load(ROOT / "articles.json")
    material = load(ROOT / "originals.json")
    check(set(rows) == set(material) == ids, "Unverified source IDs")
    for u, r in rows.items():
        proof = material[u]
        check(
            r["unit_id"] == u
            and proof["file_verified"]
            and r["file_sha256"] == proof["file_sha256"]
            and r["body_sha256"] == proof["body_sha256"] == sha(r["body_text"])
            and r["url"] == proof["source"],
            "Source identity changed",
        )
        for q in proof["excerpts"]:
            check(sha(r["body_text"][q["start"] : q["end"]]) == q["digest"], "Original quote changed")
    audit_notes(material, rows, raw)
    audit_citations(turns, rows)
    return rows, material


def audit_examples(rows):
    from . import document_examples as examples

    subjects = previous.definitions()
    demo = load(ROOT / "examples.json")
    tasks = examples.tasks()
    check(
        demo["runtime"] == transfer.fixed()["runtime"] and demo["lock"] == examples.lock(tasks), "UI runtime"
    )
    check_health(demo["health"], False)
    check(set(demo["runs"]) == set(tasks), "UI test cases")
    for k, series in demo["runs"].items():
        for i, (step, word) in enumerate(zip(series, tasks[k], strict=True)):
            entry = step["entry"]
            if isinstance(word, int):
                word = series[i - 1]["context"]["clarification"]["options"][word]
                check(entry.get("submitted_action") == "followup", "Button action changed")
            check(entry["revision"] == i + 1 and entry["message"] == word, "UI message mismatch")
            check({c["ref"] for c in entry["citations"]} == set(step["sources"]), "Wrong source list")
            for c in entry["citations"]:
                row = rows[c["unit_id"]]
                quoted = step["sources"][c["ref"]]
                source = quoted["source"]
                check(
                    all(
                        c[key] == row[key] == source[key]
                        for key in (
                            "unit_id",
                            "label",
                            "title",
                            "doc_version_id",
                            "file_sha256",
                            "body_sha256",
                            "url",
                        )
                    ),
                    "UI source identity changed",
                )
                check(
                    source["span"] == [0, len(row["body_text"]), row["body_text"]]
                    and quoted["focus"] == c["focus"] == row["body_text"][c["start"] : c["end"]],
                    "History no longer resolves to the same passage",
                )
                check(
                    norm(entry["document_info"][c["ref"]]["code"]) == norm(row["catalog_code"] or ""),
                    "Wrong code shown in source details",
                )
        last = series[-1]["entry"]
        if k == "demo-T11":
            variants = last["source_variants"]
            ids = next(iter(load(ROOT / "catalog.json")["conflicts"].values()))
            check(
                not last["citations"]
                and last["decision"]["reason"] == "conflicting_sources"
                and {(v["url"], v["page_start"], v["page_end"]) for v in variants}
                == {(rows[u]["url"], rows[u]["page_start"], rows[u]["page_end"]) for u in ids},
                "Conflicting text displayed as evidence or wrong links",
            )
        elif k.startswith("demo-"):
            ref = (fixed_cases() | fixed_cases(True))[k[5:]]
            check(
                last["status"] == "source_only"
                and last["citations"]
                and all(c["unit_id"] in ref["targets"] for c in last["citations"]),
                "Changed UI citation",
            )
        else:
            key = {"click": "B06", "combined": "B04"}.get(k, k)
            case = subjects[previous.code_for(key)]
            words = case["overview_required" if key[0] == "V" else "required"]
            check(
                series[0]["entry"]["decision"]["reason"] == "ambiguous_version"
                and last["status"] == "source_only"
                and {c["unit_id"] for c in last["citations"]} == {case["unit_id"]}
                and all(norm(word) in norm(last["answer"]) for word in words),
                "Missing evidence after version reply",
            )
