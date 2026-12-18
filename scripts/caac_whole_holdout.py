"""Reconstruct the isolated document score from a frozen program and the final cumulative journal."""
from contextlib import closing
from collections import Counter
import sqlite3

import caac_whole_validation as v
import caac_whole_validation_labels as vl
import caac_whole_metrics as metrics
import caac_whole_decode as dec
import caac_whole_roles as typed
import caac_whole_fuse as fu
import caac_whole_review as rv
from caac_whole_tasks import ctx, ensure, sg, ROOT

TRIAL = ROOT / "隔离验证首次结果.json"
COST = ROOT / "累计调用核算.json"
SEALS = {
    v.STUDY: vl.STUDY_SHA, v.CONTEXT: vl.PACKETS, v.REFERENCE: metrics.V,
    v.FIRST_LOCK: "59207759df9cf18b6d887e69b1de6701bf6c48ad9f6c622e86c03aca6285b1e3",
    v.CHECK_LOCK: "f2b51d0162a6cb43092b4add8d01e2b9e9ab8fd426dcc182a17e8472a61206d3",
    v.FIRST: "76c6c5d4631e4c84321e8d44ddd34289e4b6ed6a802e163ea3c1ee75f5008879",
    v.SECOND: "a7ee193e406004464054c37f245c54183f763c6634a05dbe3ef746d518acedbc",
    v.JOURNAL: "574330c8fbca6911803f613dffc12f65a6002ffe7393a8b713340cbc5907c209",
}


def ledger_stats(db, jobs, paid, held):
    models, routes, tokens, ends = Counter(), Counter(), Counter(), Counter()
    timeline = []
    sums = Counter()
    for j in jobs:
        row = db.execute("SELECT * FROM calls WHERE id=?", (j["id"],)).fetchone()
        usage = v.run.record(row, j)["usage"]
        key = ("V" if j["sid"].startswith("V") else "Q_U") + "/" + j["step"]
        if "/" in j["sid"]:
            key += "_atomic"
        routes[key] += 1
        sums[key] += row["spent"]
        models[usage["model"]] += 1
        ends[usage["finish"]] += 1
        tokens.update({k: usage[k] for k in ("input", "output", "hits")})
        # The service time is rounded to milliseconds. Round completion UP when reconstructing
        # a conservative peak. Stored money is in 1e-8 CNY, never a currency float.
        amount = v.task.reserve(j)
        timeline.extend([(row["start"], amount), (row["start"] + row["elapsed"] + .001, row["spent"] - amount)])
    outstanding, peak = 0, 0
    for _, delta in sorted(timeline, key=lambda x: (x[0], -x[1])):
        outstanding += delta
        peak = max(peak, outstanding)
    ensure(outstanding == sum(sums.values()) == paid and not held and peak <= v.task.CAP, "Cost audit failed")
    return dict(calls=len(jobs), models=dict(models), routes=dict(routes), payments=dict(sums),
                tokens=dict(tokens), finish=dict(ends), project_rate_only=True, peak=peak,
                paid=paid, held=held, scale=v.task.SCALE, limit=v.task.CAP, ledger=SEALS[v.JOURNAL])


def generate():
    for p, sha in SEALS.items():
        ensure(sg.file_sha(p) == sha, "V seal changed: " + p.name)
    before, jobs, _, _, mapping = v.prepare(True)
    with closing(sg.readonly(v.JOURNAL)) as db:
        paid, held = v.cumulative(db, before, jobs, True)
        cost = ledger_stats(db, before + jobs, paid, held)
        snapshot = v.run.snapshot(db, jobs, v.CHECK_LOCK)
        ensure(snapshot == ctx.read(v.SECOND), "Validation votes changed")
    cases, raw = ctx.read(v.CONTEXT), ctx.read(v.FIRST)
    decoded = dec.build(cases, raw)
    votes = snapshot["replies"]["inspect"]
    first_votes = {s: x for s, x in votes.items() if "/" not in s}
    second_votes = {s: x for s, x in votes.items() if "/" in s}
    first = rv.first_review(cases, raw, first_votes, {s: {} for s in cases})
    later = rv.second_review(cases, second_votes, mapping)
    report = dict(round1=first, round2=later, groups=rv.counts(first["votes"], "rule"),
                  acts=rv.counts(later["votes"], "act"))
    merged, final = {}, {}
    for sid, c in cases.items():
        clause = fu.clause(c, decoded["runs"]["whole"][sid], decoded["runs"]["blind"][sid], [],
                           first["votes"][sid], later["votes"][sid])
        merged[sid], final[sid] = clause, typed.retype(clause)
    # Access evaluation fields only after every hypothesis is built.
    ensure(ctx.read(v.REFERENCE) == vl.build(), "Reference prelabels changed")
    refs = metrics.reference(v.REFERENCE, metrics.V, cases)
    grades = metrics.score(refs, dict(whole=metrics.events(decoded, "whole"), blind=metrics.events(decoded, "blind"),
                                     merged={s: metrics.projection(x) for s,x in merged.items()},
                                     typed={s: metrics.projection(x) for s,x in final.items()}))
    return dict(program=vl.STUDY_SHA, sources=vl.PACKETS, predictions=decoded, checks=report,
                before=merged, first=final, grades=grades, reference=metrics.V,
                approved=0, independent_files=True, reference_authority="assistant_only"), cost


if __name__ == "__main__":
    data, cost = generate()
    ctx.freeze(TRIAL, data)
    ctx.freeze(COST, cost)
    print(sg.file_sha(TRIAL))
    metrics.short(data["grades"])
    print(data["checks"]["groups"], data["checks"]["acts"])
    print(cost)
