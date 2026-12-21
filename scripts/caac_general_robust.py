"""Post-hoc case influence and complexity checks. Keep every first-run score fixed."""
from collections import Counter

import caac_general_compare as replay
import caac_general_score as score
import caac_general_sample as sample
from caac_general_eval import METRICS, mt
from caac_general_lock import ROOT, ctx, ensure, sg

REPORT = ROOT / "09-样本构成与单文件影响.json"
STAGES = ("whole", "final")


def summarize(rows, ids):
    ids = sorted(ids)
    ensure(ids and len(ids) == len(set(ids)), "Empty or repeated subset")
    stats = {}
    for stage in STAGES:
        counts = mt.oe.aggregate(rows[s][stage] for s in ids)
        stats[stage] = {k: counts[k] for k in METRICS}
    return dict(n=len(ids), sids=ids, scores=stats)


def replay_rows(archive, first):
    rows = {}
    ensure(not archive["excluded"] and sg.file_sha(score.REPORT) == archive["first_sha"],
           "Incomplete original or historical panel")
    for tag, inputs, saved, refs in replay.historical():
        for s, c in inputs.items():
            ensure(s not in rows and s in archive["rows"] and s.startswith(tag), "Mismatched case")
            answers = [saved[k][s] for k in ("whole", "blind")]
            jobs = replay.pipeline.preview(c, s)["requests"]
            ensure(all(j["id"] == a["id"] for j, a in zip(jobs, answers, strict=True)), "Input drift")
            result = replay.pipeline.infer(c, s, *answers)
            ensure(result["issued"] == 0 and result["authority"] == "draft_only", "Release during replay")
            events = dict(whole=score.ge.raw_events(result["decode"]["primary"]),
                          final=mt.projection(result["case"]))
            rows[s] = {k: mt.oe.metrics(refs[s], val) for k, val in events.items()}
            if tag == "G":
                ensure(all(dict(rows[s][k], extra=score.ge.extra(refs[s], events[k]))
                           == first["grades"]["cases"][s][k] for k in STAGES),
                       "G case score mismatch")
    ensure(set(rows) == set(archive["rows"]), "Partial case replay")
    for group in archive["groups"].values():
        stats = summarize(rows, group["sids"])
        for stage in STAGES:
            for k in METRICS:
                ensure(stats["scores"][stage][k] == group["totals"][stage][k], "Count drift")
    return rows


def groups_by_count(data, rows):
    bands = {"1–3": (1, 3), "4–6": (4, 6), "7+": (7, None)}
    groups = data["groups"]
    counts = {s: r["references"] for s, r in data["rows"].items()}
    subsets = {name: groups[name + "_positive_in_length_band"]["sids"] for name in ("seen", "G")}
    report = {}
    for name, ids in subsets.items():
        report[name] = {}
        for band, (low, high) in bands.items():
            chosen = [s for s in ids if low <= counts[s] and (high is None or counts[s] <= high)]
            report[name][band] = summarize(rows, chosen)
        ensure(Counter(ids) == Counter(s for v in report[name].values() for s in v["sids"]),
               "Incorrect complexity partition")
    common = sorted(set(counts[s] for s in subsets["G"]) & set(counts[s] for s in subsets["seen"]))
    exact = {str(n): {name: summarize(rows, [s for s in ids if counts[s] == n])
                      for name, ids in subsets.items()} for n in common}
    return dict(length_band=data["band"], positive_only=True, by_count=report, shared_counts=exact)


def influence(rows, cases):
    ids = sorted(cases)
    one = {s: summarize(rows, [k for k in ids if k != s])["scores"]["final"] for s in ids}
    strata = sorted({v["stratum"] for v in cases.values()})
    omitted = {z: summarize(rows, [k for k in ids if cases[k]["stratum"] != z])["scores"]["final"]
               for z in strata}
    def bounds(samples):
        out = {}
        for k in METRICS:
            values = [x[k]["f1"] for x in samples.values()]
            ensure(all(v is not None for v in values), "Undefined deletion result")
            out[k] = dict(low=min(values), high=max(values))
        return out
    return dict(by_file=one, by_stratum=omitted, file_ranges=bounds(one), stratum_ranges=bounds(omitted))


def generate():
    archive = ctx.read(replay.REPORT)
    first = ctx.read(score.REPORT)
    rows = replay_rows(archive, first)
    cases = {x["id"]: x for x in ctx.read(sample.PANEL)["entries"]}
    ensure(set(cases) == set(archive["groups"]["G"]["sids"]), "Wrong external panel")
    pos = archive["groups"]["G_positive_in_length_band"]["sids"]
    zero = {k: [s for s in pos if not rows[s]["final"][k]["tp"]] for k in METRICS}
    return dict(posthoc=True, live_calls=0, issued=0, first_sha=sg.file_sha(score.REPORT),
                comparison_sha=sg.file_sha(replay.REPORT), positive_without_hit=zero,
                complexity=groups_by_count(archive, rows), influence=influence(rows, cases))


if __name__ == "__main__":
    result = generate()
    ctx.freeze(REPORT, result)
    print(result["influence"]["file_ranges"], result["influence"]["stratum_ranges"])
    for name, bands in result["complexity"]["by_count"].items():
        print(name, [(band, item["n"], item["scores"]["final"]["complete"]["f1"])
                     for band, item in bands.items()])
