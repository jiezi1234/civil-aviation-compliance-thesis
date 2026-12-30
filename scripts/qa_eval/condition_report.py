"""Offline verification of follow-up relevance, reply binding and evidence coverage."""

import argparse
from collections import Counter
import json

from .condition_audit import (
    ROOT,
    PREV,
    RUNTIMES,
    audit_proof,
    check_first_runs,
    code_for,
    definitions,
    exposure,
    page_notes,
    read_all,
    sources,
    verify_service,
)
from .judge import inspect_turn
from .paired_data import PRIVATE
from .paired_score import inspect
from .protocol import check, fingerprint, load, sha

# For the first transfer block, the original registration specified just the
# anchor for a completed case. Audit the other arms of the overview separately.
OVERVIEW = {
    "O01": ["违法所得一倍以上五倍以下", "十万元以上一百万元以下"],
    "O02": ["五万元以上五十万元以下", "一万元以上五万元以下"],
    "O03": ["高差不得大于10毫米", "高差不得大于15毫米"],
    "O04": ["责令限期改正", "逾期未改正", "1万元以上3万元以下罚款"],
    "O05": ["至少200小时", "至少50小时", "至少300小时"],
    "O06": ["小于71千克", "小于116千克"],
    "O07": ["一般不超过100Wh", "需经短途运输企业同意", "禁止携带额定能量超过160Wh"],
    "O08": ["5000元以上1万元以下", "200元以上1000元以下"],
}


def requirements(case, k):
    if "digest" not in case:
        return case
    words = case["required"]
    if k[0] in "JZV":
        words = case["overview_required"]
    if k[0] == "O":
        words = OVERVIEW[k]
    if isinstance(words, str):
        words = [words]
    return case | dict(sources=[dict(unit_id=case["unit_id"], required=words)])


def evaluate(case, key, n, t, rows, previous=None):
    audit_proof(t, rows, previous)
    ref = requirements(case, key)
    kind = key[0]
    if kind == "G":
        result = inspect(ref, key, n, t, rows)
    else:
        proxy = "C01" if kind in "LTHWXB" else "S01" if kind in "FYZIJKOEV" else key
        result = inspect_turn(ref, proxy, n, t, rows)
    if result["need"] == "clarify":
        reason = "ambiguous_document" if kind == "D" else "missing_scope"
        result["automation"] &= t["decision"]["reason"] == reason
    return result


def record(case, k, n, t, rows, note, previous=None):
    result = evaluate(case, k, n, t, rows, previous)
    check(
        note["digest"] == fingerprint(t) and type(note["accept"]) is bool and note["reason"],
        "Missing assessment or wrong output",
    )
    check(not note["accept"] or result["automation"], "Review cannot override missing evidence")
    check(result["integrity"], "Corrupt citation or session")
    return dict(
        passed=note["accept"],
        decision=result["reason"],
        need=result["need"],
        cited=result["cited"],
        missing=result["missing"],
        action=t["action"],
        excerpts=len(t["citations"]),
        reason=note["reason"],
    )


def summarize(scores, observed):
    summary = {}
    for group in sorted({k[0] for k in scores}):
        keys = sorted(k for k in scores if k.startswith(group))
        turns = [scores[k] for k in keys]
        checks = dict(
            n=len(keys),
            first=sum(ts[0]["passed"] for ts in turns),
            asked=sum(observed[k][0]["decision"]["action"] == "clarify" for k in keys),
            errors=sum(t["decision"]["action"] == "error" for k in keys for t in observed[k]),
            citations=sum(row["excerpts"] for ts in turns for row in ts),
        )
        if len(turns[0]) == 2:
            checks["refined"] = sum(ts[1]["action"] == "refine" for ts in turns)
            checks["covered"] = sum(ts[1]["passed"] for ts in turns)
            checks["linked"] = sum(ts[1]["passed"] and ts[1]["action"] == "refine" for ts in turns)

        def ok(k):
            return all(t["passed"] for t in scores[k]) and (
                len(scores[k]) == 1 or scores[k][1]["action"] == "refine"
            )

        checks["both"] = sum(ok(k) for k in keys)
        checks["failures"] = [k for k in keys if not ok(k)]
        summary[group] = checks
    return summary


def previous():
    """Use the prior published strict scores, not an imputed rerun or the edited classifier."""
    earlier = load(PREV / "scores.json")["after"]
    cases = [v for k, v in earlier.items() if k.startswith("C")]
    known = [v for k, v in earlier.items() if k.startswith("S")]
    check(len(cases) == len(known) == 14, "Original sample changed")
    return dict(
        n=len(cases),
        first=sum(ts[0]["correct"] for ts in cases),
        second=sum(ts[1]["correct"] for ts in cases),
        both=sum(all(t["correct"] for t in ts) for ts in cases),
        standalone=sum(ts[0]["correct"] for ts in known),
    )


def save_or_verify(name, data, build):
    path = ROOT / name
    if build:
        content = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        check(not PRIVATE.search(content), "Private field in report")
        path.write_text(content, encoding="utf8", newline="\n")
    else:
        check(load(path) == data, "Changed " + name)


def comparison(subjects, runs, rows, scores):
    """Put failures first. Keep the actual response alongside the expected text and its source."""
    lines = [
        "# 业务条件追问逐题核对",
        "",
        "下表只展示已见题回归。先列仍有问题的会话，再列其余两轮对话。首问有歧义时，"
        "要求先问到所缺事实。第二轮需要保留上下文、引用指定文件版本并覆盖要点。开发库原文仅用于实验核对。",
        "",
        "[返回结论和独立补测](../../16-业务条件缺失识别与主动追问机制.md) · "
        "[两轮原始记录](patch-conversations.jsonl) · [单轮原始记录](patch-singles.jsonl) · [逐轮判分](scores.json)",
        "",
    ]

    def cell(s):
        return s.replace("|", "\\|").replace("\r", "").replace("\n", "<br>")

    def ok(k):
        seq = scores["patch"][k]
        return all(r["passed"] for r in seq) and (len(seq) == 1 or seq[1]["action"] == "refine")

    def put(k):
        case = subjects[code_for(k)]
        reference = requirements(case, k)["sources"]
        messages = tasks[k]
        turns = runs["patch"][k]
        source = rows[reference[0]["unit_id"]]
        expected = "、".join(v for item in reference for v in item["required"])
        result = turns[-1]
        actual = cell(result["answer"])
        reason = scores["patch"][k][-1]["reason"]
        label = "通过" if ok(k) else "未通过"
        lines.extend([f"### {k}　{label}", "", f"**用户**　{messages[0]}", ""])
        if len(turns) == 2:
            first = scores["patch"][k][0]["reason"]
            lines.extend(
                [
                    f"**首轮答复**　{cell(turns[0]['answer'])}",
                    "",
                    f"**首轮核对**　{first}",
                    "",
                    f"**用户补充**　{messages[1]}",
                    "",
                ]
            )
        identity = "《" + source["title"] + "》" + source["label"] + "　" + source["unit_id"]
        lines.extend(
            [
                f"**目标来源**　{identity}",
                "",
                "| 末轮实际答复 | 登记的必要要点 | 目标条文原文 |",
                "|---|---|---|",
                f"| {actual} | {cell(expected)} | {cell(source['body_text'])} |",
                "",
                f"**核对结果**　{reason}",
                "",
            ]
        )

    from .condition_recheck import batches

    tasks = {t["key"]: t["messages"] for group in batches().values() for t in group}
    lines.append("## 仍未通过")
    lines.append("")
    for key in sorted(k for k in tasks if not ok(k)):
        put(key)
    for tag, title in [
        ("B", "定版补测题"),
        ("W", "第三批迁移题"),
        ("H", "第二批迁移题"),
        ("X", "第一批迁移题"),
        ("C", "上轮漏追问和承接题"),
    ]:
        lines.extend(["## " + title + "的通过项", ""])
        for key in sorted(k for k in tasks if k.startswith(tag) and ok(k)):
            put(key)
    return "\n".join(lines)


def manifest():
    files = [p for p in ROOT.iterdir() if p.is_file() and p.name != "sha256.json"]
    return {p.name: sha(p.read_text("utf8")) for p in sorted(files)}


def replay(*, build=False, pages=False, current=False):
    subjects = definitions()
    runs, ledger = read_all()
    rows, originals = sources(subjects, runs, pages=pages)
    notes = load(ROOT / "review.json")
    check(set(notes) == set(runs), "Incomplete review")
    check_first_runs(subjects, runs, notes, rows)
    summaries = {}
    scores = {}
    for arm, groups in runs.items():
        check(set(notes[arm]) == set(groups), "Review keys differ")
        results = {}
        for k, turns in groups.items():
            results[k] = [
                record(subjects[code_for(k)], k, n, t, rows, v, turns[n - 2] if n > 1 else None)
                for n, (t, v) in enumerate(zip(turns, notes[arm][k], strict=True), 1)
            ]
        summaries[arm] = summarize(results, groups)
        scores[arm] = results
    if current:
        verify_service()
    for sample in ("T", "H", "W", "B"):
        versions = {rows[r["unit_id"]]["doc_version_id"] for k, r in subjects.items() if k[0] == sample}
        check(len(versions) == 8, "Repeated sample source")
    report = dict(
        baseline=previous(),
        comparisons=summaries,
        runs=ledger,
        runtimes=RUNTIMES,
        isolation=exposure(),
        articles=len(rows),
        visual=page_notes(rows, originals, verify=pages),
        body_matches=dict(Counter(r["body_match"] for r in originals.values())),
        quote_matches=dict(Counter(e["match"] for r in originals.values() for e in r["excerpts"])),
        history_count=sum(b["turns"] for b in ledger),
        stages=sum(b["stages"] for b in ledger),
        citations=sum(len(t["citations"]) for a in runs.values() for ts in a.values() for t in ts),
    )
    save_or_verify("metrics.json", report, build)
    save_or_verify("scores.json", scores, build)
    guide = comparison(subjects, runs, rows, scores)
    path = ROOT / "逐题核对.md"
    if build:
        check(not PRIVATE.search(guide), "Unexpected private content")
        path.write_text(guide, encoding="utf8", newline="\n")
    else:
        check(path.read_text("utf8") == guide, "Changed comparison")
    save_or_verify("sha256.json", manifest(), build)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pages", action="store_true", help="Reopen the archived files and compare the original pages."
    )
    parser.add_argument("--current", action="store_true", help="Verify the deployed runtime as well.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--build", action="store_true", help="Rewrite derived totals only.")
    action.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    report = replay(build=args.build, pages=args.pages, current=args.current)
    print(report["history_count"], "turns", report["citations"], "citations", report["articles"], "articles")
    for arm, keys in [("before", "BEV"), ("live", "BEV"), ("patch", "CXHWBFEVSL")]:
        for key in keys:
            row = report["comparisons"][arm][key]
            print(arm, key, row["n"], row["first"], row["both"], row["failures"])


if __name__ == "__main__":
    main()
