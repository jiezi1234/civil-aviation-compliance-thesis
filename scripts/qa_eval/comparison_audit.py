"""Verify frozen, token-free API replies independently of model and search services."""

from datetime import datetime
import json
from pathlib import Path

from . import comparison_run as run, comparison_score as score
from . import condition_audit, condition_recheck, document_audit, document_run, document_transfer
from .link_regression import check_health
from .paired_data import PRIVATE, parse
from .paired_run import calls
from .protocol import ROOT, check, fingerprint, load, norm, save_new, sha
from .replay import ROW_FIELDS

REPORT = run.REPORT
SPEC = {
    "cases": run.SPEC,
    "free": "c18a57d5bfb28e69231020e9a390a619c41cc585b8525ae6b3775454af4d846a",
    "transfer": "41b36a2299663315c62c5e9cdcc680c07fcb3cbdd6f9b0e55da7ace3a27c5143",
    "challenge": "a55e8296978af5154198bece752ca847768e20d13386281ad7c1e9bab873894c",
    "stress": "37a4cf0f52921a9fd8596e837c22174fd6ea95b70faaea5d867c02c65fce20d5",
}
SETS = {"focus": "cases", "probe": "transfer", "challenge": "challenge", "stress": "stress", "free": "free"}
REGRESSION = ("conversations", "singles", "documents", "editions")
FOCUS = ("focus", "stress", *REGRESSION)
BLOCKS = {
    "before": ["focus"],
    "priorhold": ["probe"],
    "scope": ["stress"],
    "stress": ["stress"],
    "release": FOCUS,
    "hold": ["probe"],
    "shipping": [*FOCUS, "probe", "repeat"],
    "extra": ["challenge"],
    "final": [*FOCUS, "probe", "repeat", "challenge"],
    "free": ["free"],
    "active": ["focus", "free", "choice", "follow"],
}
REPEAT = [("focus", "V01"), ("stress", "R05"), ("editions", "P05"), ("probe", "P10"), ("probe", "P27")]


def spec(name):
    s = load(REPORT / (name + ".json"))
    check(fingerprint(s) == SPEC[name], "Changed questions or rubric")
    return s


def batches():
    tasks = {k: run.messages(v) for k, v in SETS.items()}
    tasks.update(condition_recheck.batches())
    tasks.update(documents=document_run.questions(), editions=document_transfer.batches(False)["probe"])
    tasks["repeat"] = [
        {"key": f"{name}{key}-{i}", "messages": next(q["messages"] for q in tasks[name] if q["key"] == key)}
        for i in range(1, 4)
        for name, key in REPEAT
    ]
    follow = load(REPORT / "follow.json")
    check(
        fingerprint(follow) == "0e7d969ee65e3b31fc1ebcdc97372d5208011af52cac7993b7d46a0afdd3ff68",
        "Changed follow-up",
    )
    tasks["follow"] = follow["tasks"]
    tasks["choice"] = [
        dict(
            key="F10",
            messages=[
                tasks["free"][9]["messages"][0],
                "《关于印发《运输机场鸟击及动物侵入防范管理办法》的通知》",
            ],
        )
    ]
    return tasks


def locked(current):
    base = document_transfer.fixed()["runtime"]
    pre = load(REPORT / "freeze.json")
    post = load(REPORT / "shipping-freeze.json")
    final = load(REPORT / "final-freeze.json")
    check(
        spec("free")["freeze"] == fingerprint(final) and final["at"] < spec("free")["locked"],
        "Free arm inputs",
    )
    check(
        final["runtime"] == fingerprint(final["sources"])
        and all(final[k] == post[k] for k in ("fixed", "scoring", "runner")),
        "Final framework drift",
    )
    check(final["web"] == load(REPORT / "web.json")["files"], "Web release differs")
    active = load(REPORT / "active-freeze.json")
    changed = {k for k, v in final["sources"].items() if active["sources"].get(k) != v}
    check(
        changed == {"comparison.py", "clarification.py"}
        and active["runtime"] == fingerprint(active["sources"])
        and all(active[k] == final[k] for k in ("fixed", "web", "scoring", "runner")),
        "Document choice hotfix drift",
    )
    runtimes = dict(
        active=active["runtime"],
        final=final["runtime"],
        free=final["runtime"],
        before=base,
        priorhold=base,
        release=pre["runtime"],
        hold=pre["runtime"],
        shipping=post["runtime"],
        extra=post["runtime"],
    )
    for name, version in [("transfer", pre), ("challenge", post)]:
        s = spec(name)
        check(s["freeze"] == fingerprint(version) and version["at"] < s["locked"], "Not post-freeze")
        check(version["runtime"] == fingerprint(version["sources"]), "Source tree changed")
        check(
            version["runner"] == sha(Path(run.__file__).read_text("utf8"))
            and version["scoring"] == sha(Path(score.__file__).read_text("utf8"))
            and version["fixed"] == SPEC["cases"],
            "Runner or criteria changed",
        )
        ids = {r["unit_id"] for r in s["cases"]}
        check(len(ids) == len(s["cases"]) and not ids.intersection(s["excluded"]), "Holdout overlap")
    if current:
        from .scope_regression import source_hashes

        check(source_hashes() == active["sources"], "Current Agent differs from the tested one")
        web = {
            p.name: sha(p.read_text("utf8"))
            for p in (ROOT / "scripts/qa_dev/web").glob("*")
            if p.suffix in {".html", ".css", ".js"}
        }
        check(web == load(REPORT / "web.json")["files"], "Client assets changed")
    return runtimes


def audit_order(turn, messages):
    """Bind the text under a heading to that specific item's positions, even for repeated E1."""
    records = score.audit_turn(turn, messages)
    if not records:
        return
    b = turn["breakdown"]

    def evidence(addresses):
        return "\n".join("[" + a["ref"] + "] " + score.quoted(turn, a) for a in addresses)

    groups = ["共同依据\n" + evidence(b["common"])] if b["common"] else []
    for i, item in enumerate(b["items"], 1):
        title = item["label"] if b["group"] else f"{i}. " + item["label"]
        lines = evidence(item["evidence"]) or "本轮核对的原文未直接说明这一项。"
        groups.append(title + "\n" + lines)
    text = "\n\n".join(groups)
    check(turn["answer"] == text or turn["answer"].startswith(text + "\n\n"), "Quote under wrong label")
    check(not b["gaps"] or all(x in turn.get("unanswered", "") for x in b["gaps"]), "Missing gap")


def read(name, tasks, runtime, earliest):
    raw = parse((REPORT / (name + ".jsonl")).read_text("utf8"))
    head, end = raw[0], raw[-1]
    code = fingerprint(head["code"])
    check(not runtime or code == runtime, "Wrong implementation for " + name)
    check_health(head["health"], False)
    check(
        head["kind"] == "start" and end["kind"] == "end" and head["locked"] == fingerprint(tasks),
        "Input batch changed",
    )
    stamp = datetime.fromisoformat(head["started"])
    if earliest:
        check(stamp >= datetime.fromisoformat(earliest), "Ran before registration")
    sessions = {}
    for case, item in zip(tasks, raw[1:-1], strict=True):
        key = case["key"]
        turns = item["turns"]
        check(
            item["key"] == key
            and item["request_sha256"] == fingerprint(case)
            and key not in sessions
            and len(turns) == len(case["messages"]),
            "Question or order changed",
        )
        for i, t in enumerate(turns, 1):
            check(t["history_ok"] and t["ms"] >= 0, "Unverified history")
            audit_order(t, case["messages"][:i])
        next_stamp = datetime.fromisoformat(item["ended"])
        check(next_stamp >= stamp, "Unexpected history order")
        stamp = next_stamp
        sessions[key] = turns
    all_turns = [t for ts in sessions.values() for t in ts]
    check(
        end["sessions"] == len(sessions)
        and end["calls"] == sum(map(calls, all_turns)) <= 450
        and datetime.fromisoformat(end["finished"]) >= stamp,
        "Incomplete run",
    )
    return sessions, dict(
        code=code,
        started=head["started"],
        finished=end["finished"],
        sessions=len(sessions),
        turns=len(all_turns),
        calls=end["calls"],
        digest=fingerprint(raw),
        citations=sum(len(t["citations"]) for t in all_turns),
    )


def read_all(current):
    tasks, hashes = batches(), locked(current)
    runs, meta = {}, {}
    specs = {k: spec(v) for k, v in SETS.items()}
    for arm, groups in BLOCKS.items():
        for group in groups:
            name = arm + "-" + group
            start = specs.get(group, {}).get("locked")
            if arm == "active":
                start = load(REPORT / "active-freeze.json")["at"]
            if arm == "final":
                start = load(REPORT / "final-freeze.json")["at"]
            runs[name], meta[name] = read(name, tasks[group], hashes.get(arm), start)
    return runs, meta


def emit(filename, data, build):
    path = REPORT / filename
    if build and not path.exists():
        save_new(path, data)
    check(load(path) == data, "Inconsistent artifact " + filename)


def audit_pages(rows, material, raw):
    notes = load(REPORT / "page-notes.json")
    check(
        set(notes) == {k for k, v in material.items() if v["body_match"] != "normalized"},
        "Missing visual check",
    )
    if raw:
        from .originals import page_text
        from .paired_originals import differences
    for uid, note in notes.items():
        check(
            note["body"] == rows[uid]["body_sha256"] and note["figure"] and note["note"], "Missing page note"
        )
        if not raw:
            continue
        t = page_text(raw[uid])
        diff = [list(x) for x in differences(rows[uid]["body_text"], t)]
        check(
            sha(norm(t)) == note["page"]
            and (
                diff == note.get("changes")
                or sha(json.dumps(diff, ensure_ascii=False)) == note.get("changes_sha256")
            ),
            "Page text changed",
        )


def sources(runs, *, build, pages):
    sessions = {
        name + "/" + k: ts
        for name, batch in runs.items()
        if name.partition("-")[2] in SETS or name.endswith(("-choice", "-follow"))
        for k, ts in batch.items()
    }
    targets = [x for name in ("cases", "transfer", "challenge") for x in spec(name)["cases"]]
    ids = {c["unit_id"] for c in targets}
    ids.update(c["unit_id"] for ts in sessions.values() for t in ts for c in t["citations"])
    ids.update(
        p["unit"]
        for ts in sessions.values()
        for t in ts
        for p in (t.get("clarification") or {}).get("proofs", [])
    )
    raw = None
    if pages or build:
        raw = document_audit.read_rows(ids)
        emit("articles.json", {u: {k: r[k] for k in ROW_FIELDS} for u, r in raw.items()}, build)
        emit("originals.json", document_audit.pages_for(raw, sessions), build)
    rows, material = load(REPORT / "articles.json"), load(REPORT / "originals.json")
    check(set(rows) == set(material) == ids, "Missing or extra articles")
    for uid, r in rows.items():
        p = material[uid]
        check(
            p["file_verified"]
            and r["unit_id"] == uid
            and p["file_sha256"] == r["file_sha256"]
            and r["url"] == p["source"]
            and p["body_sha256"] == r["body_sha256"] == sha(r["body_text"]),
            "Article changed",
        )
    for c in targets:
        r = rows[c["unit_id"]]
        check(
            c["digest"] == r["body_sha256"]
            and all(norm(w) in norm(r["body_text"]) for claim in c["claims"] for w in claim),
            "Gold text absent",
        )
        if c["key"].startswith("N"):
            check(norm(r["title"]) not in spec("challenge")["excluded_titles"], "Repeated comparison title")
    for case in spec("free")["cases"]:
        original = next(c for c in targets if c["key"] == case["origin"])
        check(
            all(case[k] == original[k] for k in ("claims", "digest", "unit_id", "expected", "gaps")),
            "Reused target drift",
        )
    audit_pages(rows, material, raw)
    known = load(condition_audit.ROOT / "articles.json") | load(document_audit.ROOT / "articles.json") | rows
    for batch in runs.values():
        document_audit.audit_citations(batch, known)
    return known, material


def audit_examples(rows):
    from . import comparison_examples as ui

    data = (REPORT / "examples.json").read_text("utf8")
    check(not PRIVATE.search(data), "Unexpected private field")
    demo = json.loads(data)
    tasks = ui.tasks()
    check(demo["lock"] == ui.lock(load(REPORT / "active-freeze.json")["sources"], tasks), "Example drift")
    check_health(demo["health"], False)
    check(set(demo["runs"]) == set(tasks), "Unexpected examples")
    links = turns = 0
    for k, seq in demo["runs"].items():
        messages = []
        for i, (item, word) in enumerate(zip(seq, tasks[k], strict=True)):
            t = item["entry"]
            if type(word) is int:
                word = seq[i - 1]["context"]["clarification"]["options"][word]
                check(t.get("submitted_action") == "followup", "Wrong action")
            check(t["message"] == word and t["revision"] == i + 1, "Wrong user input")
            messages.append(word)
            check({c["ref"] for c in t["citations"]} == set(item["sources"]), "Wrong source count")
            audit_order(t, messages)
            b = t.get("breakdown")
            if b:
                links += len(b["common"]) + sum(len(x["evidence"]) for x in b["items"])
            for c in t["citations"]:
                raw = item["sources"][c["ref"]]
                row = rows[c["unit_id"]]
                check(
                    all(
                        row[f] == c[f] == raw["source"][f]
                        for f in (
                            "unit_id",
                            "title",
                            "label",
                            "file_sha256",
                            "doc_version_id",
                            "body_sha256",
                            "url",
                        )
                    )
                    and raw["source"]["span"] == [0, len(row["body_text"]), row["body_text"]]
                    and raw["focus"] == c["focus"] == row["body_text"][c["start"] : c["end"]],
                    "Example proof changed",
                )
            turns += 1
    return dict(sessions=len(tasks), turns=turns, links=links)
