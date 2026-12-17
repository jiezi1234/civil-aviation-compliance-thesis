"""Independent, paired offline scoring of both association protocols on the original Q scale."""
from collections import Counter, defaultdict
from contextlib import closing
import asyncio
import json

import caac_open_eval as ev
import caac_typed_roles as typed
import caac_validation_eval as prior
from caac_typed_roles import baseline, pilot, ox, sg, flash, pack, read, file_sha, ensure

RESULT = sg.OUT / "重新关联核验.json"
SHEET = pilot.PANEL.parent / "33-重新关联逐条结果.md"
ORDER = ("legacy", "numeric", "typed")


async def replay():
    jobs = baseline.jobs()
    ensure(baseline.manifest(jobs) == read(baseline.LOCK), "Request lock drift")
    plan, frozen = typed.plan()
    ensure(frozen == read(typed.LOCK), "Typed lock drift")
    old = flash.LIMIT
    try:
        with closing(sg.readonly(baseline.LEDGER)) as db:
            flash.LIMIT = baseline.CAP
            one = await baseline.execute(jobs, db, flash.Session(db))
        with closing(sg.readonly(typed.LEDGER)) as db:
            flash.LIMIT = frozen["ledger_cap"]
            two = await typed.execute(plan, frozen, db, flash.Session(db))
    finally:
        flash.LIMIT = old
    ensure(one == read(baseline.REPLIES) and two == read(typed.REPLIES), "Replay mismatch")
    return one, two


def shapes():
    forms = Counter()
    with closing(sg.readonly(baseline.LEDGER)) as db:
        for r in db.execute("SELECT reply FROM calls"):
            for e in json.loads(r[0])["events"]:
                a = e["action"]
                forms["triple" if isinstance(a, list) and len(a) == 3 else
                      "pair_numeric" if isinstance(a, list) and len(a)==2 and type(a[1]) is int else
                      "action_id" if type(a) is int else "other"] += 1
    return dict(forms)


def status(replies):
    events = [x for r in replies.values() for x in r["events"]]
    rejected = [x for r in replies.values() for x in r["rejected"]]
    return dict(count=len(events), nonempty=sum(bool(r["events"]) for r in replies.values()),
                accounted=sum(r["accounted"] for r in replies.values()),
                rejected=dict(Counter(x["reason"] for x in rejected)),
                observed_issues=dict(Counter(i[1] for e in events for i in e["issues"])),
                events_with_issues=sum(bool(x["issues"]) for x in events),
                new_actions=sum(x.get("selector", False) is None for x in events))


def links(events):
    return Counter(ev.old_score.units(events)["relation"])


def crossing(batch, ref, before, after):
    old, current = ev.options(batch, "legacy"), ev.options(batch, "open")
    a, b = links(before), links(after)
    trace = []
    for e in ev.old_score.units(ref)["relation"]:
        action, field, term = e
        x, y = a[e]>0, b[e]>0
        a[e] -= int(x)
        b[e] -= int(y)
        offered = lambda stage: action in stage[0] and term in stage[1]
        trace.append(dict(action=action, field=field, term=term, old_hit=x, typed_hit=y,
                          legacy_offered=offered(old), typed_offered=offered(current)))
    return trace


def check_groups(gold, output):
    checks = []
    refs = {s["sample_id"]: s["reference"] for s in gold["samples"]}
    for q in gold["probes"]:
        if q["test"] != "group":
            continue
        sid = q["sample"]
        for i in q["indices"]:
            target = refs[sid][i]
            same = [x for x in output[sid]["events"] if ev.action(x)==ev.action(target)]
            ok = len(same)==1 and same[0]["conditions"]==q["members"] and same[0]["logic"]==q["logic"]
            checks.append(dict(sample=sid, action=target["focus"], ok=ok, expected=len(q["members"]),
                               observed=len(same[0]["conditions"]) if len(same)==1 else None,
                               logic=same[0]["logic"] if len(same)==1 else None))
    return checks


def analyze(one, two):
    ensure(file_sha(pilot.direct.v.LABELS)==pilot.direct.base.LABEL_SHA, "Label drift")
    labels = read(pilot.direct.v.LABELS)
    old = read(pilot.OLD / "分阶段评分.json")["current"]
    pairs = read(pilot.INPUT)["samples"]
    seq = defaultdict(list)
    cases = {}
    diff, avail = Counter(), defaultdict(Counter)
    for r, prev in zip(labels["samples"], old, strict=True):
        sid, ref = r["sample_id"], r["reference"]
        ensure(sid==prev["sample_id"] and r["body_sha256"]==pairs[sid]["packet"]["source"]["body_sha256"], "Drift")
        x = dict(legacy=prev["predicted"], numeric=one["samples"][sid]["events"], typed=two["samples"][sid]["events"])
        rows = {}
        for key, events in x.items():
            rows[key] = ev.metrics(ref, events)
            seq[key].append(dict(scores=rows[key], sample_id=sid))
        ensure(all(prev["scores"][k] == m for k,m in rows["legacy"].items()), "A score drift")
        trace = crossing(pairs[sid], ref, x["legacy"], x["typed"])
        for t in trace:
            before, after = t["old_hit"], t["typed_hit"]
            diff["kept" if before and after else "lost" if before else "gained" if after else "missed"] += 1
            cls = "old" if t["legacy_offered"] else "new" if t["typed_offered"] else "outside"
            avail[cls].update(total=1, legacy=int(before), typed=int(after))
        cases[sid] = dict(scores=rows, trace=trace)
    stats = {k: ev.aggregate(r["scores"] for r in seq[k]) for k in ORDER}
    for results in stats.values():
        for k, n in (("relation",228),("action",87),("complete",87)):
            ensure(results[k]["tp"]+results[k]["fn"]==n, "Denominator drift")
    usage = dict(numeric=one["usage"], typed=two["usage"])
    total = sum(round((z["peak_yuan"] + z["held_yuan"])*flash.SCALE) for z in usage.values())
    ensure(total <= baseline.CAP, "Spend exceeded cap")
    return dict(usage=usage, total_yuan=total/flash.SCALE, cap_yuan=baseline.CAP/flash.SCALE,
                stats=stats, transition=dict(diff), by_availability=dict(avail), numeric_forms=shapes(),
                diagnostics=dict(numeric=status(one["samples"]), typed=status(two["samples"])),
                relation_interval=prior.paired(seq["legacy"], seq["typed"]),
                groups=check_groups(labels,two["samples"]), cases=cases, published=0,
                sha256={f.name:file_sha(f) for f in (baseline.LOCK, typed.LOCK, baseline.LEDGER, typed.LEDGER,
                        baseline.REPLIES, typed.REPLIES, pilot.INPUT, pilot.direct.v.LABELS)})


def worksheet(result):
    lines = ["# 33　重新关联逐条结果", "", "返回[第 33 篇](../33-先定位动作再开放抽取与重新关联.md)。"
             "同一动作的所有字段都与参考一致才计入完整事件。每格依次列出角色关系命中、多报、漏报。", "",
             "| 样本 | 旧混合方案 | 数字编号 | 分型编号 | 分型后完整事件 | 旧命中转漏项 | 新增命中 |",
             "| --- | --- | --- | --- | ---: | ---: | ---: |"]
    for sid, row in result["cases"].items():
        values = [sid]
        for key in ORDER:
            r = row["scores"][key]["relation"]
            values.append(f'{r["tp"]} / {r["fp"]} / {r["fn"]}')
        values.append(row["scores"]["typed"]["complete"]["tp"])
        values.extend([sum(x["old_hit"] and not x["typed_hit"] for x in row["trace"]),
                       sum(x["typed_hit"] and not x["old_hit"] for x in row["trace"])])
        lines.append("| " + " | ".join(map(str, values)) + " |")
    lines += ["", "## 条件组", "", "必须同时命中动作、逻辑、成员、顺序和原文起止位置。", "",
              "| 样本 | 动作 | 预期项数 | 预测项数 | 预测逻辑 | 判定 |", "| --- | --- | ---: | ---: | --- | --- |"]
    for g in result["groups"]:
        lines.append("| " + " | ".join(map(str, [g["sample"], g["action"][2], g["expected"],
                    g["observed"] if g["observed"] is not None else "未对齐", g["logic"] or "未对齐",
                    "匹配" if g["ok"] else "未通过"])) + " |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    result = analyze(*asyncio.run(replay()))
    sg.save(RESULT, result)
    SHEET.write_bytes(worksheet(result).encode())
    print(pack({k:result[k] for k in ("diagnostics","total_yuan","transition","by_availability","relation_interval")}))
    print(pack({k:[d[v] for v in ("action","relation","complete")] for k,d in result["stats"].items()}))
