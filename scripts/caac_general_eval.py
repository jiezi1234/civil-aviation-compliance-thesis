"""Pre-registered scoring. No requests, fitting, or post-hoc alignment of boundaries."""
from collections import Counter, defaultdict
from random import Random

import caac_whole_metrics as mt
import caac_whole_review as rv
from caac_whole_tasks import ensure

METRICS = ("action", "relation", "complete")
ROLES = tuple(mt.align.ROLES.values())
SEED = 20261221
N_BOOT = 5000
old = mt.oe.old_score


def signature(e):
    return old.units([e])["complete"][0], e.get("mode", "未知")


def raw_events(decoded):
    events = mt.align.as_raw(decoded)
    modes = [r["m"] for r in decoded["rules"] for _ in r["acts"]]
    return [dict(e, mode=m) for e, m in zip(events, modes, strict=True)]


def same(x):
    return not x["fp"] and not x["fn"]


def ratio(a, b):
    return round(a / b, 6) if b else None


def extra(ref, actual):
    """Additional endpoints. An unknown reference mode is not counted as a known mode."""
    a, b = defaultdict(list), defaultdict(list)
    for e in ref:
        a[mt.oe.action(e)].append(e["mode"])
    for e in actual:
        b[mt.oe.action(e)].append(e.get("mode", "未知"))
    aligned = [(x[0], b[k][0]) for k, x in a.items() if len(x) == len(b[k]) == 1 and x[0] != "未知"]
    return dict(strict_mode=old.compare(map(signature, ref), map(signature, actual)),
                known=sum(e["mode"] != "未知" for e in ref), aligned=len(aligned),
                agree=sum(u == v for u, v in aligned),
                modes=[list(pair) for pair in aligned], empty_truth=not ref, empty_output=not actual)


def detail(rows):
    return dict(strict_mode=mt.oe.aggregate([{"x": r["strict_mode"]} for r in rows])["x"],
                mode_known=sum(r["known"] for r in rows), mode_aligned=sum(r["aligned"] for r in rows),
                mode_agree=sum(r["agree"] for r in rows),
                negative=sum(r["empty_truth"] for r in rows),
                negative_fp=sum(r["empty_truth"] and not r["empty_output"] for r in rows),
                missed_positive=sum(not r["empty_truth"] and r["empty_output"] for r in rows),
                empty_output=sum(r["empty_output"] for r in rows))


def interval(values):
    seq = sorted(v for v in values if v is not None)
    n = len(seq)
    return dict(valid=n, low=seq[int((n-1)*.025)] if n else None, high=seq[int((n-1)*.975)] if n else None)


def bootstrap(per, families, names):
    """Resample complete file families, using the same draws across all methods."""
    ids = sorted(set(families.values()))
    rng = Random(SEED)
    draws = [[rng.randrange(len(ids)) for _ in ids] for _ in range(N_BOOT)]
    result = {}
    for metric in METRICS:
        by_name = {}
        for name in names:
            units = []
            for fid in ids:
                rows = [per[s][name][metric] for s in sorted(per) if families[s] == fid]
                tp, fp, fn = [sum(r[k] for r in rows) for k in ("tp", "fp", "fn")]
                units.append((2*tp, 2*tp+fp+fn))
            by_name[name] = [ratio(sum(units[i][0] for i in draw), sum(units[i][1] for i in draw))
                             for draw in draws]
        result[metric] = dict(f1={name: interval(values) for name, values in by_name.items()},
                              final_minus={name: interval([round(a-b, 6) if a is not None and b is not None
                                                          else None for a, b in zip(by_name["final"], values)])
                                           for name, values in by_name.items() if name != "final"})
    return dict(family_count=len(ids), n=N_BOOT, seed=SEED, percentile_95=result)


def grade(refs, outputs, families, strata):
    ensure(set(outputs) == {"whole", "blind", "final"}, "Unplanned endpoint")
    ensure(all(set(t) == set(refs) for t in [families, strata, *outputs.values()]), "Unpaired test")
    grades = mt.score(refs, outputs)
    per, additions = grades["cases"], {}
    for name, predictions in outputs.items():
        by_id = {s: extra(refs[s], predictions[s]) for s in sorted(refs)}
        for s in refs:
            per[s][name]["extra"] = by_id[s]
        additions[name] = detail(list(by_id.values()))
        additions[name]["exact_cases"] = sum(same(per[s][name]["complete"]) for s in refs)
        additions[name]["positive_exact_cases"] = sum(bool(refs[s]) and same(per[s][name]["complete"]) for s in refs)
        additions[name]["exact_families"] = sum(all(same(per[s][name]["complete"]) for s in refs
                                                   if families[s] == group) for group in set(families.values()))
    def subset(group, name):
        sids = sorted(s for s in refs if strata[s] == group)
        return dict(sids=sids, metrics=mt.oe.aggregate(
            {k: per[s][name][k] for k in METRICS} for s in sids))
    groups = {group: {name: subset(group, name) for name in outputs} for group in sorted(set(strata.values()))}
    return dict(**grades, diagnostics=additions, strata=groups,
                uncertainty=bootstrap(per, families, sorted(outputs)))


def decisions(items):
    """Three-way classification, keeping abstentions in both conditional denominators."""
    table = {k: dict(accept=0, reject=0, undecided=0) for k in ("supported", "unsupported")}
    for truth, vote in items:
        ensure(type(truth) is bool, "Missing control truth")
        tag = vote.get("tag") if vote.get("usable") else None
        outcome = "accept" if tag in rv.GOOD else "reject" if tag in rv.BAD else "undecided"
        table["supported" if truth else "unsupported"][outcome] += 1
    pos, neg = table["supported"], table["unsupported"]
    n = sum(pos.values()) + sum(neg.values())
    return dict(n=n, matrix=table, false_accept=ratio(neg["accept"], sum(neg.values())),
                false_reject=ratio(pos["reject"], sum(pos.values())),
                undecided=ratio(pos["undecided"] + neg["undecided"], n))


def raw_audit(refs, primary, votes):
    """Diagnostic only. One-to-one exact match is a surface proxy, never semantic ground truth."""
    checks = []
    for sid in sorted(refs):
        left = Counter(map(signature, refs[sid]))
        ids = ["act/" + a["id"] for r in primary[sid]["rules"] for a in r["acts"]]
        for key, e in zip(ids, raw_events(primary[sid]), strict=True):
            sig = signature(e)
            valid = left[sig] > 0
            if valid:
                left[sig] -= 1
            checks.append((valid, votes[sid].get(key, {})))
    return decisions(checks)
