"""Paired comparison with fixed Q references. Only exact substring indexing, no role inference."""
import asyncio
from collections import Counter
import json

import caac_direct_llm as direct
import caac_fourth_eval as ev

p, v, require, load = direct.p, direct.v, direct.require, direct.load
score = ev.score.score
FIELDS = tuple(score.ROLES)
RESULT = direct.OUT/"直接抽取对照.json"


def span(text, value, problems):
    index = None
    if isinstance(value, list) and len(value) == 2 and type(value[1]) is int:
        value, index = value
    if not isinstance(value, str) or not value:
        problems.append("bad_span")
        return (-1, -1, direct.batch.encode(value))
    hits = [i for i in range(len(text)) if text.startswith(value, i)]
    if index is None and len(hits) == 1:
        index = 1
    if index is None or not 1 <= index <= len(hits):
        problems.append("not_literal" if not hits else "occurrence")
        return (-1, -1, value)
    a = hits[index-1]
    return (a, a + len(value), value)


def parse(text, rec):
    if rec["reply"] is None:
        return [], [], ["no_response"]
    issues = [] if rec["usage"]["finish"] == "stop" else ["truncated"]
    try:
        raw = json.loads(rec["reply"])
        if not isinstance(raw, dict) or not isinstance(raw.get("events"), list):
            raise ValueError("events")
    except (ValueError, TypeError):
        return [], [], issues + ["invalid_json"]
    events, groups = [], []
    for i, item in enumerate(raw["events"]):
        if not isinstance(item, dict):
            issues.append("bad_event")
            item = {}
        kind = item.get("kind")
        if kind not in ("要求", "后果"):
            issues.append("bad_kind")
            kind = "invalid"
        event = dict(kind=kind, focus=span(text, item.get("focus"), issues))
        for key in FIELDS:
            event[key] = []
            vals = item.get(key, [])
            if not isinstance(vals, list):
                issues.append("bad_array")
                vals = [vals]
            for elem in vals:
                if (key == "conditions" and isinstance(elem, dict) and len(elem) == 1
                        and next(iter(elem)) in ("any", "all") and isinstance(next(iter(elem.values())), list)):
                    logic, terms = next(iter(elem.items()))
                    members = [span(text, w, issues) for w in terms]
                    groups.append(dict(event=i, logic=logic, members=members))
                    event[key].extend(members)
                else:
                    event[key].append(span(text, elem, issues))
        events.append(event)
    return events, groups, issues


def evaluate(ref, events):
    gold, pred = (score.units(items) for items in (ref["reference"], events))
    common = set(gold["action"]) & set(pred["action"])
    for u in (gold, pred):
        u["roles_on_matched_actions"] = [edge for edge in u["relation"] if edge[0] in common]
        u["position"] = [a[1] for a in u["action"]]
    metrics = {k:score.compare(gold[k], pred[k]) for k in
               ("action","要求","后果","mention","relation",*FIELDS,"complete","relaxed","focuses",
                "roles_on_matched_actions","position")}
    errors = {k:dict(missed=score.diff(gold[k],pred[k]), extra=score.diff(pred[k],gold[k]))
              for k in ("action","relation")}
    return dict(sample_id=ref["sample_id"], predicted=events, scores=metrics, errors=errors)


def probes(labels, rows):
    results = ev.third.probes(labels, rows, dict(facts=[]))
    by_id = {row["sample_id"]:row for row in rows}
    refs = {s["sample_id"]:s["reference"] for s in labels["samples"]}
    for test in results:
        if test["test"] != "group":
            continue
        sid = test["sample"]
        row = by_id[sid]
        members = list(map(tuple, test["members"]))
        checks = []
        for i in test["indices"]:
            ids = [j for j,e in enumerate(row["predicted"])
                   if ev.third.signature(e) == ev.third.signature(refs[sid][i])]
            exact = any(g["event"] in ids and g["logic"] == test["logic"] and
                        list(map(tuple, g["members"])) == members for g in row["groups"])
            coverage = max((len(set(members) & set(map(tuple, row["predicted"][j]["conditions"])))
                            for j in ids), default=0)
            checks.append(dict(found=bool(ids), covered=coverage, total=len(members),
                               passed=len(ids)==1 and exact and coverage==len(members)))
        test.update(details=checks, passed=all(c["passed"] for c in checks))
    return results


def paired(a,b,field):
    def project(rows):
        return [dict(scores={"relation":r["scores"][field]}, sample_id=r["sample_id"]) for r in rows]
    left, right = project(a), project(b)
    def f1(seq):
        return ev.score.summary(seq)["relation"]["f1"]
    omit = {}
    for i,row in enumerate(a):
        omit[row["sample_id"]] = round(f1(right[:i]+right[i+1:])-f1(left[:i]+left[i+1:]), 7)
    return dict(delta=round(f1(right)-f1(left),7), interval=ev.score.paired(left, right), omit=omit)


def analyze(replies, usage):
    panel = load(v.PANEL)["samples"]
    labels = load(v.LABELS)
    report = load(v.OUT/"独立评估统计.json")
    baseline = load(v.OUT/"分阶段评分.json")["current"]
    out = []
    for sample, ref, old, rec in zip(panel, labels["samples"], baseline, replies, strict=True):
        require(sample["sample_id"] == old["sample_id"] == ref["sample_id"] == rec["sample_id"], "Pair drift")
        require(evaluate(ref, old["predicted"])["scores"] == old["scores"], "Old scoring mismatch")
        events, groups, issues = parse(sample["job"]["targets"][0]["text"], rec)
        out.append(dict(evaluate(ref, events), groups=groups, issues=issues))
    stats = ev.score.summary(out)
    prior = report["stats"]["current"]
    for k in ("action","relation","complete",*FIELDS):
        require(stats[k]["tp"]+stats[k]["fn"] == prior[k]["tp"]+prior[k]["fn"], "Reference drift")
    paired_scores = {k:paired(baseline,out,k) for k in ("action","relation","complete")}
    tests = probes(labels, out)
    delta = ev.audit.v10.old.prev.changes(baseline, json.loads(json.dumps(out)))
    return dict(lock=p.sha(direct.LOCK.read_bytes()), ledger=p.sha(direct.DB.read_bytes()),
                usage=usage, hybrid_usage=report["usage"], issues=dict(Counter(x for r in out for x in r["issues"])),
                hybrid=prior, direct=stats, paired=paired_scores, relation_delta=delta, rows=out,
                probes=tests, hybrid_probes=report["probes"]["current"])


if __name__ == "__main__":
    result = analyze(*asyncio.run(direct.run()))
    direct.batch.write_json(RESULT, result)
    print(result["issues"], result["usage"])
    for k, obj in result["paired"].items():
        print(k,result["direct"][k],obj["delta"],obj["interval"])
