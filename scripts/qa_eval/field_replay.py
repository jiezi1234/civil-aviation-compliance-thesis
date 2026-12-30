"""Offline replay. --build assembles one completed run. Verification does not contact a model."""

import argparse
from collections import Counter
from pathlib import Path

from . import field_data as data
from .field_diagnosis import address_probe, diagnose
from .field_metrics import LABELS, summarize, passed
from .field_page import render
from .field_protocol import ARMS, REPORT, WORK
from .field_score import EVENTS
from .protocol import check, fingerprint, load, norm, save_new, sha


def audit_pages(originals, rows, raw):
    """Compare all original carriers, including articles used only by a wrong or candidate answer."""
    affected = sorted(u for u, p in originals.items() if p["body_match"] != "normalized")
    notes = load(REPORT / "page-notes.json")
    check(sorted(notes) == affected, "Unreviewed raw pages")
    if raw:
        from .originals import page_text
        from .paired_originals import differences
    for slot, uid in enumerate(affected, 1):
        note = notes[uid]
        check(
            note["figure"] == slot
            and note["note"]
            and note["body"] == rows[uid]["body_sha256"]
            and note["diffs"],
            uid,
        )
        if raw:
            text = page_text(raw[uid])
            check(
                sha(norm(text)) == note["page_text"]
                and [list(z) for z in differences(rows[uid]["body_text"], text)] == note["diffs"],
                "Unstable PDF witness",
            )
    return dict(
        formats=dict(Counter(p["format"] for p in originals.values())),
        matches=dict(Counter(p["body_match"] for p in originals.values())),
        excerpts=dict(Counter(e["match"] for p in originals.values() for e in p["excerpts"])),
        differences=len(affected),
        files=len({p["file_sha256"] for p in originals.values()}),
        articles=len(originals),
    )


def markdown(plan, scores, reviews):
    out = [
        "# 逐题核对索引",
        "",
        "点击题号可打开对应会话。先列闲聊后答错的会话，再列其他错题。明细包括所有轮次，按每版各自的实际结果判定。",
        "",
        "| 题号 | 场景 | 首句 | 旧版 | 新版 | 新版未通过的轮次及原因 |",
        "|---|---|---|---|---|---|",
    ]

    def order(k):
        a = scores["after"][k]
        if k[0] in "BSRVG":
            return (4, k)
        if k.startswith("I") and not a[-1]["passed"]:
            return (0 if scores["after"]["B" + k[1:]][-1]["passed"] else 1, k)
        return (3 if passed(a) else 2, k)

    for k in sorted(plan, key=order):
        status = ["通过" if passed(scores[a][k]) else "未通过" for a in ARMS]
        bad = [(n, j) for n, j in enumerate(scores["after"][k], 1) if not j["passed"]]
        text = "<br>".join(f"第{n}轮 " + (reviews[j["card"]]["note"] or EVENTS[j["event"]]) for n, j in bad)
        n = len(plan[k]) if k.startswith("I") or not bad else bad[0][0]
        fields = [
            f"[{k}](逐题核对.html#{k}-{n}-after)",
            LABELS[k[0]],
            plan[k][0]["message"],
            *status,
            text or "—",
        ]
        out.append("| " + " | ".join(s.replace("|", "&#124;") for s in fields) + " |")
    return "\n".join(out) + "\n"


def text_file(name, text, build):
    path = REPORT / name
    if build and not path.is_file():
        with path.open("x", encoding="utf8", newline="\n") as stream:
            stream.write(text)
    check(text == path.read_text("utf8"), "Rendered output differs: " + name)


def replay(*, build=False, pages=False, current=False, source_only=False):
    if current:
        data.verify_current()
    plan, runs, times = data.read_runs(collect=build)
    rows, originals, raw = data.sources(plan, runs, build=build, pages=pages)
    if source_only:
        check(build, "Only used when assembling a complete study")
        print("Assembled sources", len(rows))
        return
    visual = audit_pages(originals, rows, raw)
    if build and not (REPORT / "reviews.json").exists():
        save_new(REPORT / "reviews.json", load(WORK / "verdicts.json"))
    reviews = load(REPORT / "reviews.json")
    judgments = data.evaluate(plan, runs, rows, reviews)
    stats = summarize(judgments, runs)
    diagnosis = diagnose(stats, judgments, runs)
    report = dict(
        registered=data.REGISTERED, stats=stats, blocks=times, sources=visual, review_cards=len(reviews)
    )
    if build or current:
        if build and (WORK / "rows.json").exists():
            full = load(WORK / "rows.json")
        else:
            from .field_lock import development

            full = development()
        check(fingerprint(full) == load(REPORT / "isolation.json")["rows"], "Unknown diagnostic pool")
        data.save_verify("directory.json", address_probe(plan, diagnosis["after"]["flips"], full), build)
    check(set(load(REPORT / "directory.json")) == set(stats["paired"]["cells"]["loss"]), "Probe coverage")
    for filename, value in (("grades", judgments), ("report", report), ("diagnosis", diagnosis)):
        data.save_verify(filename + ".json", value, build)
    text_file("逐题核对.md", markdown(plan, judgments, reviews), build)
    text_file("逐题核对.html", render(plan, runs, judgments, reviews, rows, stats), build)
    expected = (
        "rubric.md freeze.json lock.json cases.json blind.json prior.json isolation.json "
        "before.jsonl after.jsonl articles.json originals.json page-notes.json reviews.json "
        "grades.json report.json diagnosis.json directory.json 逐题核对.md 逐题核对.html"
    ).split()
    hashes = {f: sha((REPORT / f).read_text("utf8")) for f in expected}
    hashes.update(
        {
            p.name: sha(p.read_text("utf8"))
            for p in sorted(Path(__file__).parent.glob("field_*"))
            if p.suffix in {".py", ".html"}
        }
    )
    data.save_verify("manifest.json", hashes, build)
    print(
        "Verified",
        len(times),
        "blocks",
        len(judgments["after"]) * 2,
        "sessions",
        sum(len(ts) for one in runs.values() for ts in one.values()),
        "turns",
        fingerprint(hashes),
    )
    for arm in ARMS:
        row = stats["arms"][arm]
        print(arm, row["primary"], row["full"]["calls"], "stages")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--build", action="store_true")
    parser.add_argument("--pages", action="store_true", help="Recompute physical original text comparisons")
    parser.add_argument(
        "--current", action="store_true", help="Recheck full source inventory and development database"
    )
    parser.add_argument("--sources-only", action="store_true", help="Assemble witnesses before visual review")
    args = parser.parse_args()
    replay(build=args.build, pages=args.pages, current=args.current, source_only=args.sources_only)


if __name__ == "__main__":
    main()
