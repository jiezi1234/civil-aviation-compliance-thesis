"""Score candidate availability separately from actual role hypotheses and final outcomes."""
from __future__ import annotations

from collections import Counter, defaultdict

import caac_holdout_score as old_score
import caac_open_pilot as pilot
import caac_source_graph as sg
from caac_open_pilot import ox, read, ensure, digest, pack, file_sha

REPORT = sg.OUT / "开放抽取回放.json"
SHEET = pilot.PANEL.parent / "33-动作与角色逐条核对.md"
STAGES = ("legacy", "normalized", "expanded_actions", "with_lists", "open")


def action(x):
    return x["kind"], tuple(x["focus"])


def options(batch, stage):
    packet = batch["packet"]
    if stage == "legacy":
        actions = {(k, tuple(v)) for k, v in batch["old_actions"]}
    else:
        actions = {action(a) for a in packet["actions"] if stage != "normalized" or "normalized" in a["channels"]}
    terms = set(map(tuple, batch["old_terms"]))
    if stage == "with_lists":
        terms |= {tuple(v) for group in packet["lists"] for v in group["members"]}
    if stage == "open":
        terms |= {tuple(t["span"]) for t in packet["terms"]}
    return actions, terms


def availability(batch, ref):
    out = {}
    trace = []
    rels = old_score.units(ref)["relation"]
    for stage in STAGES:
        aa, tt = options(batch, stage)
        counts = Counter(actions=len(aa), terms=len(tt), action_hit=sum(action(x) in aa for x in ref),
                         reference_actions=len(ref), reference_relations=len(rels))
        for a, k, v in rels:
            counts["both" if a in aa and v in tt else "no_action" if a not in aa else "no_term"] += 1
        out[stage] = dict(counts)
    old, open_ = [options(batch, s) for s in ("legacy", "open")]
    for a, k, v in rels:
        trace.append(dict(action=a, field=k, term=v, before=a in old[0] and v in old[1],
                          offered_action=a in open_[0], offered_term=v in open_[1]))
    return out, trace


def selected(draft, mode):
    events = []
    for claim in draft["claims"]:
        x = claim["action"]
        evidence = {c: {tuple([v["field"], tuple(v["span"])]) for v in claim["links"]
                      if v["field"] and v["channel"] == c} for c in ("legacy", "independent")}
        keep = evidence["legacy"] | evidence["independent"] if mode == "union" else \
            evidence["legacy"] & evidence["independent"]
        if mode == "agreement" and not {"normalized", "independent"}.issubset(x["channels"]):
            continue
        event = dict(kind=x["kind"], focus=x["focus"])
        for k in ox.FIELDS:
            event[k] = sorted([v for f, v in keep if k == f])
        events.append(event)
    return events


def metrics(expected, actual):
    return {k: old_score.compare(old_score.units(expected)[k], old_score.units(actual)[k])
            for k in ("action", "relation", "complete", *ox.FIELDS)}


def aggregate(rows):
    counts = defaultdict(Counter)
    for row in rows:
        for k, values in row.items():
            counts[k].update({j: values[j] for j in ("tp", "fp", "fn")})
    return {k: old_score.metrics(**v) for k, v in counts.items()}


def score_batches(inputs, drafts, labels, replied=None):
    ensure(drafts["input_sha"] == digest(pack(inputs)), "Stale draft")
    rows = {}
    totals, fields = defaultdict(Counter), defaultdict(Counter)
    changes, exceptions = Counter(), Counter()
    sets = ["union", "agreement"]
    if replied is not None:
        sets.append("rebound")
        ensure(replied["input_sha"] == file_sha(pilot.INPUT) and
               set(replied["samples"]) == set(inputs["samples"]), "Missing or mismatched rebind")
    for r in labels["samples"]:
        sid, ref = r["sample_id"], r["reference"]
        f, d = inputs["samples"][sid], drafts["samples"][sid]
        packet = f["packet"]
        ensure(r["unit_id"] == packet["source"]["unit_id"] and
               r["body_sha256"] == packet["source"]["body_sha256"], "Unpaired scoring")
        ensure(ox.request_id(packet) == f["request_id"], "Request drift")
        stages, trace = availability(f, ref)
        for s, counts in stages.items():
            totals[s].update(counts)
        for x in trace:
            pair = x["offered_action"] and x["offered_term"]
            changes["kept" if pair and x["before"] else "gained" if pair else
                    "lost" if x["before"] else "still_missing"] += 1
            fields[x["field"]].update(dict(total=1, old=int(x["before"]), offered=int(pair)))
        predictions = {k: selected(d, k) for k in ("union", "agreement")}
        if replied is not None:
            reply = replied["samples"][sid]
            ensure(reply["request_id"] == f["request_id"], "Stale action bindings")
            predictions["rebound"] = reply["events"]
        scores = {key: metrics(ref, pred) for key, pred in predictions.items()}
        held = Counter(x["reason"] for x in d["held"])
        exceptions.update(held)
        rows[sid] = dict(stages=stages, trace=trace, held=dict(held), hypotheses=scores,
                         offered_groups=[dict(logic=g["logic_hint"], size=len(g["members"]),
                                              issues=g["issues"]) for g in packet["lists"]])
    ensure(set(rows) == set(inputs["samples"]) == set(drafts["samples"]), "Missing cases")
    return dict(counts=dict(totals), changes=dict(changes), fields=dict(fields), held=dict(exceptions),
                hypotheses={k: aggregate(r["hypotheses"][k] for r in rows.values()) for k in sets}, cases=rows)


def worksheet(r):
    lines = ["# 33　动作与角色逐条核对", "", "对应[第 33 篇](../33-先定位动作再开放抽取与重新关联.md)。"
             "数字按完整原文位置计算。可选表示动作与片段都在请求清单内。最右两列是未通过审核的离线建议。", "",
             "| 样本 | 参考关系 | 原可选 | 现可选 | 缺动作 | 仅缺片段 | 旧关联需重判 | 合并命中 / 多报 | 一致命中 / 多报 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for sid, row in r["cases"].items():
        counts = row["stages"]
        o = counts["open"]
        seq = [sid, o["reference_relations"], counts["legacy"].get("both", 0),
               o.get("both", 0), o.get("no_action", 0), o.get("no_term", 0), row["held"].get("action_changed", 0)]
        for k in ("union", "agreement"):
            m = row["hypotheses"][k]["relation"]
            seq.append(f'{m["tp"]} / {m["fp"]}')
        lines.append("| " + " | ".join(map(str, seq)) + " |")
    lines += ["", "## 仍需补充的原文", "",
              "下表为请求清单的覆盖检查。模型可在清单外用原文补充。缺动作时同一行也可能缺少片段。", "",
              "| 样本 | 动作及起点 | 字段 | 参考片段及起点 | 缺项 |", "| --- | --- | --- | --- | --- |"]
    for sid, case in r["cases"].items():
        for x in case["trace"]:
            if x["offered_action"] and x["offered_term"]:
                continue
            missing = "、".join(v for k, v in (("offered_action", "动作"), ("offered_term", "片段")) if not x[k])
            _, (a, _, word) = x["action"]
            n, _, term = x["term"]
            lines.append(f'| {sid} | {word} @{a} | {x["field"]} | {term} @{n} | {missing} |')
    return "\n".join(lines) + "\n"


def run():
    inputs = read(pilot.INPUT)
    drafts = read(pilot.DRAFT)
    labels = pilot.direct.v.LABELS
    ensure(file_sha(labels) == pilot.direct.base.LABEL_SHA, "Reference changed")
    r = score_batches(inputs, drafts, read(labels))
    r.update(input_sha=file_sha(pilot.INPUT), draft_sha=file_sha(pilot.DRAFT), label_sha=file_sha(labels),
             new_model_calls=0, official_claims=0)
    sg.save(REPORT, r)
    SHEET.write_bytes(worksheet(r).encode())
    print(pack({"stage": r["counts"], "transition": r["changes"], "held": r["held"]}))
    for k, x in r["hypotheses"].items():
        print(k, pack({field: x[field] for field in ("action", "relation", "complete")}))


if __name__ == "__main__":
    run()
