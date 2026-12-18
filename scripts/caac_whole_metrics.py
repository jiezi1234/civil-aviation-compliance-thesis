"""Exact legacy scoring and distinct text-checkpoint coverage. Never imported by generation."""
from collections import Counter
from copy import deepcopy

import caac_fourth_panel as fourth
import caac_open_eval as oe
import caac_whole_align as align
import caac_whole_checklist as checklist
import caac_whole_decode as dec
import caac_whole_fuse as fu
import caac_whole_roles as typed
import caac_whole_validation as v
from caac_whole_tasks import ctx, ensure, sg, ROOT

LABEL = "bae3773cf32bd57f95e8944a295e226905f6a32593f1b8dbe5f19a3e94c351c7"
U = "247b3708f62d5ea1b29ea5b3ea7b040742b9427a5f2d422939e55c3306d85ded"
V = "af2179f82c1f4b42661d55208953f291b8816d6abb514c61d4c0a0fe407ccf0a"
REPORT = ROOT / "精确评价与配对实验.json"


def reference(path, sha, cases):
    ensure(sg.file_sha(path) == sha, "Reference changed")
    result = {}
    for row in ctx.read(path)["samples"]:
        sid = row["sample_id"]
        src = cases[sid]["T"]
        ensure(sid not in result and all(src[k] == row[k] for k in ("unit_id", "body_sha256")), "Unpaired labels")
        for event in row["reference"]:
            for x in [event["focus"], *[z for f in align.ROLES.values() for z in event[f]]]:
                sg.span(src["span"][2], *x)
        result[sid] = row["reference"]
    return result


def projection(data):
    """Project explicitly scoped roles into legacy sets for scoring only. Do not flatten inferred parents."""
    result = []
    for e in data["cards"]:
        ev = deepcopy(e["event"])
        if "scope" in e:
            ev["conditions"] = align.unique(ev["conditions"] + e["scope"]["outer"])
        result.append(ev)
    return result


def score(labels, stages):
    ensure(labels and stages, "Empty study")
    per = {sid: {k: oe.metrics(expected, answers[sid]) for k, answers in stages.items()}
           for sid, expected in sorted(labels.items())}
    return dict(totals={k: oe.aggregate(row[k] for row in per.values()) for k in stages}, cases=per)


def events(raw, key):
    return {k: align.as_raw(x) for k, x in raw["runs"][key].items()}


def actors(prev, final, references):
    counts, rows = Counter(), []
    for sid in references:
        old_events = {p["id"]: p["event"] for p in prev[sid]}
        for x in final[sid]["cards"]:
            earlier = [old_events[k] for k in x["origin"]["previous"]]
            e = x["event"]
            if not earlier:
                continue
            was = align.unique(v for p in earlier for v in p["actors"])
            now = e["actors"]
            if was:
                continue
            ref = [p for p in references[sid] if oe.action(p) == oe.action(e)]
            state = ("empty" if not now else "no_aligned_reference" if not ref else "exact"
                     if len(ref) == 1 and sorted(ref[0]["actors"]) == now else "different")
            counts[state] += 1
            rows.append(dict(sid=sid, focus=e["focus"], result=state, actors=now, source=x["subjects"]["basis"]))
    return dict(total=len(rows), counts=dict(counts), items=rows)


def pair(cases, decoded, labels):
    sids = ctx.paired(cases)
    ensure(set(sids) == set(decoded["runs"]["alone"]), "Wrong pair subset")
    sub = {s: labels[s] for s in sids}
    stages = {k: events(decoded, k) for k in ("alone", "whole")}
    out = score(sub, stages)
    stats = {}
    for name in stages:
        stats[name] = dict(anchored_refs=sum(len(x["ref"]) for s in sids for x in decoded["runs"][name][s]["rules"]),
                           unlicensed_refs=sum(1 for s in sids for x in decoded["runs"][name][s]["rules"]
                                               for e in x["issues"] if e["field"].startswith("ref")))
    out["ids"], out["context"] = sids, stats
    return out


def text_check(data, row):
    a = row["focus"]
    items = [x for x in data["cards"] if dec.contains(x["event"]["focus"], a)]
    if len(items) != 1:
        return dict(found=False, passes=False, issues=["missing_or_repeated_focus"])
    x = items[0]
    e = x["event"]
    who = e["actors"] + x["subjects"]["topics"]
    quotes = [w[2] for w in (who + x["bodies"] + x["num"] + e["times"] + e["conditions"] +
                             e["materials"] + e["recipients"] + [q["span"] for q in x["amounts"]]
                             + ([e["cue"]] if e["cue"] else []))]
    gaps = [f"actor:{k}" for k in row["actor_contains"] if not any(k in w[2] for w in who)]
    gaps.extend(f"detail:{k}" for k in row["requires"] if not any(k in z for z in quotes))
    return dict(found=True, passes=not gaps, issues=gaps)


def u_check(final):
    ensure(sg.file_sha(checklist.PATH) == U and checklist.source_sheet() == ctx.read(checklist.PATH),
           "Additional textual checks changed")
    rows = [dict(row, **text_check(final[row["sid"]], row)) for row in ctx.read(checklist.PATH)["entries"]]
    return dict(total=len(rows), found=sum(x["found"] for x in rows), covered=sum(x["passes"] for x in rows),
                rows=rows, status="partial_textual_coverage_only")


def without_prior(cases, decoded, report):
    out = {}
    for sid, case in cases.items():
        current = fu.clause(case, decoded["runs"]["whole"][sid], decoded["runs"]["blind"][sid], [],
                            report["round1"]["votes"][sid], report["round2"]["votes"][sid])
        out[sid] = typed.retype(current)
    return out


def compare(cases, decoded, review, original, final):
    refs = reference(fourth.LABELS, LABEL, cases)
    prev = align.previous(cases)
    no_prior = without_prior(cases, decoded, review)
    result = score(refs, dict(previous={s: [r["event"] for r in prev[s]] for s in refs},
                              whole=events(decoded, "whole"), blind=events(decoded, "blind"),
                              merged={s: projection(original[s]) for s in refs},
                              typed={s: projection(final[s]) for s in refs},
                              no_prior={s: projection(no_prior[s]) for s in refs}))
    return dict(development=result, matched_actors=actors(prev, final, refs),
                paired=pair(cases, decoded, refs), checkpoints=u_check(final))


def short(data):
    for k, v1 in data["totals"].items():
        print(k, *(f'{f} {v1[f]["tp"]}/{v1[f]["fp"]}/{v1[f]["fn"]} {v1[f]["f1"]}' for f in
                   ("action", "relation", "complete")))


if __name__ == "__main__":
    final, dec_, rep = fu.rebuild()
    result = compare(ctx.read(ctx.CONTEXT)["cases"], dec_, rep, final["cases"], typed.generate(final)["cases"])
    sg.save(REPORT, result)
    short(result["development"])
    short(result["paired"])
    print(result["paired"]["context"], result["matched_actors"]["counts"], result["checkpoints"]["covered"])
