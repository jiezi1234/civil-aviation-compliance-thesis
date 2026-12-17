"""Exploratory comparisons on the fixed fourth panel. No live inference or rule changes."""
from collections import Counter
import json
import random

from caac_fourth_report import read, ev

v, p, require = ev.v, ev.p, ev.require
OUTPUT = v.OUT / "跨版本补充对照.json"


def percentiles(rows):
    """Unstratified file bootstrap for absolute scores, supplementary to paired deltas."""
    rng = random.Random(20261217)
    keys = ("action", "relation", "complete")
    totals = {key: [(r["scores"][key]["tp"], 2*r["scores"][key]["tp"] +
                    r["scores"][key]["fp"] + r["scores"][key]["fn"]) for r in rows] for key in keys}
    values = {k: [] for k in keys}
    for _ in range(5000):
        indices = [rng.randrange(len(rows)) for _ in rows]
        for key, counts in totals.items():
            tp, den = map(sum, zip(*(counts[i] for i in indices)))
            if den:
                values[key].append(2*tp/den)
    return {k: dict(seed=20261217, draws=len(vals), low=sorted(vals)[int(.025*len(vals))],
                    high=sorted(vals)[int(.975*len(vals))]) for k, vals in values.items() if vals}


def compare(old, new):
    fields = ("action", "relation", "complete", *p.LISTS[:-1])
    deltas = {}
    for a, b in zip(old, new, strict=True):
        sid = a["sample_id"]
        require(sid == b["sample_id"], "File pair mismatch")
        for field in fields:
            before, after = a["scores"][field], b["scores"][field]
            require(before["tp"] + before["fn"] == after["tp"] + after["fn"], "Reference drift")
        if a["predicted"] != b["predicted"]:
            deltas[sid] = {k: dict(before=a["scores"][k], after=b["scores"][k])
                           for k in fields if a["scores"][k] != b["scores"][k]}
    return dict(role_comparison=ev.paired(old, new), changed=deltas)


def condition_gaps(rows, labels, panel):
    """Count missed condition incidences once, separately from missed group tests."""
    groups = {x["sample"] for x in labels["probes"] if x["test"] == "group"}
    counts = {}
    for row, sample in zip(rows, panel["samples"], strict=True):
        sid = row["sample_id"]
        require(sid == sample["sample_id"], "Wrong grouping")
        key = "group_probes" if sid in groups else "penalties" if sample["group"] == "处罚分支" else "others"
        info = counts.setdefault(key, dict(samples=[], missing_action=0, matched_action=0, total=0))
        info["samples"].append(sid)
        errors = row["errors"]
        missing = [a for a, role, _ in errors["relation"]["missed"] if role == "conditions"]
        require(len(missing) == row["scores"]["conditions"]["fn"], "Missing condition drift")
        heads = Counter((x["kind"], tuple(x["focus"])) for x in row["predicted"])
        for kind, focus in missing:
            info["matched_action" if heads[kind, tuple(focus)] else "missing_action"] += 1
        info["total"] += len(missing)
    return counts


def analyze():
    plan = ev.run.frozen()
    panel, labels = (json.loads(path.read_bytes()) for path in (v.PANEL, v.LABELS))
    stages, report = read("分阶段评分"), read("独立评估统计")
    require(report["lock"] == p.sha(v.LOCK.read_bytes()), "Wrong experiment")
    for db in (ev.run.A_DB, ev.run.R_DB):
        require(report["ledgers"][db.name] == p.sha(db.read_bytes()), "Ledger drift")
    # The third independent run used the scope-v8 engine. Replay it on Q, never on N.
    old, graph, bypass = ev.third.pipeline(plan, read("动作证据"), read("角色记录"))
    require(old["scope"]["version"] == "scope-v8" and sorted(bypass) == report["unavailable_roles"],
            "Different engine or missing replies")
    structure = read("结构证据")
    graph10 = ev.v10.preview(plan, structure)
    ev.audit.v10.verify(structure, graph10)
    bundles = dict(old, structure=structure, structure_graph=ev.audit.v10.admitted(structure, graph10))
    saved, probes = {}, {}
    for key, bundle in bundles.items():
        result = ev.score.evaluate(labels, bundle)
        saved[key] = json.loads(json.dumps(result, ensure_ascii=False))
        if key in ("initial", "structure"):
            require(saved[key] == stages[key], "Baseline replay mismatch")
        if key in ("scope", "admitted", "structure_graph"):
            probes[key] = ev.third.probes(labels, result, bundle)
    require(len(graph["action_nodes"]) == len(old["admitted"]["facts"]), "Graph baseline drift")
    pairs = (("scope", "structure"), ("scope", "current"), ("admitted", "structure_graph"),
             ("structure_graph", "prior_graph"), ("admitted", "graph"))
    merged = {**saved, **stages}
    comparisons = {a+"_to_"+b: compare(merged[a], merged[b]) for a, b in pairs}
    gaps = condition_gaps(stages["current"], labels, panel)
    expected = read("补充诊断")["by_role"]["conditions"]
    require(sum(x["missing_action"] for x in gaps.values()) == expected.get("动作未对齐", 0)
            and sum(x["total"] for x in gaps.values()) == sum(expected.values()), "Condition gap drift")
    return dict(analysis="post_hoc", lock=report["lock"], source=old["scope"]["version"],
                reference_panel="Q", bypass=bypass, old_nodes=len(graph["action_nodes"]),
                structure_nodes=len(graph10["action_nodes"]), condition_gaps=gaps,
                stats={k: ev.score.summary(r) for k, r in saved.items()}, probes=probes,
                comparisons=comparisons, intervals={k: percentiles(stages[k]) for k in ("current", "graph")},
                rows={k: saved[k] for k in ("scope", "admitted", "structure_graph")})


if __name__ == "__main__":
    data = analyze()
    ev.run.batch.write_json(OUTPUT, data)
    print(data["source"], data["condition_gaps"])
    for name, pair in data["comparisons"].items():
        print(name, list(pair["changed"]), pair["role_comparison"]["change"])
