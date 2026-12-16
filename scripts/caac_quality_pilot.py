"""Regenerate an offline review queue for the archived graph pilot. No approvals or API calls."""
from collections import Counter
from contextlib import closing
import json
import sqlite3

import caac_fact_graph as graph
from caac_prompt_pilot import load_jobs, targets

OUT = graph.DATA / "quality-pilot-v1"
ROUTES = {"sample_pool": "候选抽检", "model_review": "建议模型复核", "human_review": "人工核对"}
QUESTIONS = {
    "actor_unspecified": "本句能否定位执行主体？缺少依据时留空。",
    "actor_scope": "并列主体分别负责哪个动作？",
    "check_time_scope": "期限和起算事件是否都限定当前动作？",
    "uncertain": "对照原句检查模型标出的疑点。",
    "modal_scope": "原句有无明确规范词？核对并列范围或陈述语气，不补写原文没有的规范词。",
    "mapping": "核对尚未表达的限定或条件组合。",
    "unmapped": "当前转换规则未覆盖，先核对事实类别与映射规则。",
}


def history(record):
    steps = [r["step"] for r in record["rounds"]]
    allowed = (["direct"], ["direct", "review"], ["split", "review"],
               ["split", "enrich"], ["split", "enrich", "review"])
    graph.check(steps in allowed and steps[0] == record["route"], "Unexpected review history")
    graph.check(all(r["usage"]["finish"] == "stop" for r in record["rounds"]), "Incomplete output")
    return steps


def local_issues(trace, items):
    # Fact numbers in the archived checks start at zero. Global issues must not disappear.
    result = []
    for issue in trace["source_issues"]:
        key, sep, name = issue.partition(":")
        if sep and key.isdecimal():
            graph.check(int(key) < len(items), "Issue refers to a missing fact")
            if int(key) == trace["index"]:
                result.append(name)
        elif sep and key.startswith("T") and key != items[trace["index"]]["target"]:
            graph.check(any(x["target"] == key for x in items), "Unrepresented target")
        else:
            result.append(issue)
    return result


def classify(entry, issues, reviewed):
    fact = entry.get("original") or entry["fact"]
    reasons = list(issues)
    if "requirement_id" not in entry:
        reasons.append("unmapped")
    else:
        if not fact["actors"]:
            reasons.append("actor_unspecified")
        if fact["uncertain"]:
            reasons.append("uncertain")
        for note in entry["notes"]:
            if note in (fact["uncertain"], "不生成责任主体边"):
                continue
            reasons.append("modal_scope" if note.startswith("未在本片段定位明确规范词") else "mapping")
    reasons = sorted(set(reasons))
    if not reasons:
        return "sample_pool", reasons
    # Only a question answerable from the target may consume the job's one review round.
    if not reviewed and set(reasons) <= {"actor_scope", "check_time_scope", "modal_scope"}:
        return "model_review", reasons
    return "human_review", reasons


def find_context(db, job, target, fact):
    """Surface a same-version alias clause as a lead. Never assign an actor from it."""
    if fact["actors"] or not fact["materials"]:
        return []
    leads = []
    for ctx in job["context_only"]:
        if ctx["role"] != "alias_definition" or not any(m in ctx["text"] for m in fact["materials"]):
            continue
        row = db.execute("SELECT * FROM units WHERE unit_id=?", (ctx["unit_id"],)).fetchone()
        graph.check(row is not None and row["doc_version_id"] == target["doc_version_id"], "Context version")
        body = row["body_text"]
        a, b = ctx["start"], ctx["end"]
        graph.check(graph.digest(body.encode()) == row["body_sha256"] and body[a:b] == ctx["text"],
                    "Context body")
        a = max(body.rfind(c, 0, a) for c in "。，；\n") + 1
        if fact["focus"] in body[a:b]:
            leads.append(dict(unit_id=row["unit_id"], label=row["label"], quote=body[a:b],
                              body_sha256=row["body_sha256"], start=a, end=b, role="context_only"))
    return leads


def prepare():
    files = [graph.INPUT / x for x in graph.CASES]
    data, report = graph.build(files)
    graph.check(graph.dump(data) == (graph.OUT / "候选子图.json").read_bytes(), "Graph changed")
    graph.check(graph.dump(report) == (graph.OUT / "事实映射与校验.json").read_bytes(), "Mapping changed")
    jobs, ids = load_jobs()
    by_job = {j["job_id"]: j for j in jobs}
    evidence = {e["evidence_id"]: e for e in data["evidence"]}
    checks, steps = {}, {}
    for path in files:
        checked = json.loads(path.read_bytes())
        raw = json.loads(path.with_name(path.name.replace(".checked.json", ".json")).read_bytes())
        checks[path.name] = checked
        steps[path.name] = history(raw)
    cards = []
    with closing(sqlite3.connect((graph.DATA / graph.DATASET / "corpus.sqlite3").as_uri()+"?mode=ro",
                                 uri=True)) as db:
        db.row_factory = sqlite3.Row
        for entry in report["lineage"] + report["unmapped"]:
            tr = entry["trace"]
            name, i = tr["input_file"], tr["index"]
            checked = checks[name]
            fact = entry.get("original") or entry["fact"]
            job = by_job[tr["job_id"]]
            target = targets(job)[fact["target"]]
            graph.check(ids[target["unit_id"]] == tr["sample_id"], "Sample mismatch")
            issues = local_issues(tr, checked["items"])
            action, reasons = classify(entry, issues, "review" in steps[name])
            ev = evidence[entry["evidence_id"]]
            cards.append(dict(
                sample_id=tr["sample_id"], job_id=tr["job_id"], index=i, title=target["title"],
                label=target["label"], source_flags=tr["source_flags"], steps=steps[name],
                checked_sha256=tr["checked_sha256"], fact=fact, evidence=ev,
                requirement_id=entry.get("requirement_id"), assertion_ids=entry.get("assertion_ids", []),
                corrections=[c for c in checked["corrections"] if c["index"] == i],
                context_leads=find_context(db, job, target, fact),
                next_action=action, reasons=reasons, review_status="pending",
                questions=[QUESTIONS.get(r, "核对原始检查项 "+r) for r in reasons],
            ))
    graph.check(len(cards) == report["facts"], "Incomplete review queue")
    return dict(graph_sha256=report["graph_sha256"], counts=dict(Counter(c["next_action"] for c in cards)),
                proposed_review_jobs=sorted({c["job_id"] for c in cards if c["next_action"] == "model_review"}),
                cards=cards)


def worksheet(queue):
    lines = ["# 事实校核工作单", "", "仅供核对。程序会重新生成此文件，人工意见应另存并关联任务号、事实序号及校核文件哈希。",
             "所有事实均待核。序号从 0 开始。区间不含右端。查看[完整清单](./事实校核清单.json)。", ""]
    previous = None
    for card in queue["cards"]:
        f, ev = card["fact"], card["evidence"]
        loc = ev["source_locator"]
        if previous != ev["unit_id"]:
            lines += [f'## {card["sample_id"]}　《{card["title"]}》{card["label"]}', "",
                      f'[PDF 第 {loc["page_start"]} 页](../2026-12-15/{loc["path"]}#page={loc["page_start"]})'
                      f'　来源提示　{card["source_flags"] or "无"}　已执行　{" → ".join(card["steps"])}', ""]
            previous = ev["unit_id"]
        lines += [f'### {f["focus"]}　{ROUTES[card["next_action"]]}', "",
                  f'正文 [{ev["start_offset"]}, {ev["end_offset"]})　任务 `{card["job_id"]}`　事实序号 {card["index"]}', "",
                  "> " + f["quote"], "",
                  "**主体**　" + ("、".join(f["actors"]) or "未明示"), ""]
        for c in card["corrections"]:
            lines.append("- 程序已将信息系统移至渠道限定。" if c["rule"] == "system_channel"
                         else "- 程序已按原文恢复连接词和连续条件短语。")
        lines += ["- "+s for s in card["questions"]] or ["- 未触发语义疑点，抽检时核对遗漏、主体与时限。"]
        for lead in card["context_leads"]:
            lines.append(f'- 跨条线索仅供核对。{lead["label"]}写有“{lead["quote"]}”。')
        lines.append("")
    return "\n".join(lines).encode()


if __name__ == "__main__":
    result = prepare()
    OUT.mkdir(exist_ok=True)
    (OUT / "事实校核清单.json").write_bytes(graph.dump(result))
    (OUT / "校核工作单.md").write_bytes(worksheet(result))
    print(result["counts"], result["proposed_review_jobs"])
