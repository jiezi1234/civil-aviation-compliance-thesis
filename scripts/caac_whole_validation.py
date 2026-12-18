"""Freeze inference before viewing V. Cumulative paid budget shared with all prior experiments."""
import argparse
from contextlib import closing
import os
import sqlite3

import caac_whole_review as review
import caac_whole_focus as focus
import caac_whole_inspect as inspect
import caac_whole_validation_panel as panel
from caac_whole_focus import task, ctx, sg, run, ensure, ROOT

PANEL_SHA = "fa9ffb11b7f3b3802b63390ec3966904e76665c2bc6720d3123840745613b882"
CONTEXT = ROOT / "隔离验证上下文.json"
STUDY = ROOT / "验证程序锁.json"
FIRST_LOCK = ROOT / "隔离抽取请求锁.json"
CHECK_LOCK = ROOT / "隔离复核请求锁.json"
FIRST = ROOT / "隔离抽取原始回放.json"
SECOND = ROOT / "隔离复核原始回放.json"
JOURNAL = ROOT / "末轮累计账本.sqlite3"
REFERENCE = ctx.DOC / "39-隔离文件参考预标注.json"
VERSIONS = ("validation", "validation_panel", "focus", "integrity", "tasks", "run", "panel", "context",
            "decode", "review", "firewall", "inspect", "align", "scope", "fuse", "roles")


def pin():
    ensure(sg.file_sha(panel.V) == PANEL_SHA, "Changed V sample")
    files = [sg.ROOT / "scripts" / ("caac_whole_" + k + ".py") for k in VERSIONS]
    files.extend(sg.ROOT / "scripts" / ("caac_" + k + ".py") for k in (
        "source_graph", "open_extract", "rule_logic", "rule_quantity", "rule_measures",
        "holdout_score", "open_eval", "batch", "flash"))
    return dict(panel=PANEL_SHA, input=ctx.gate.SOURCE_SHA, capital=task.CAP,
                programs={p.name: sg.file_sha(p) for p in files}, frozen_cost=sg.file_sha(focus.JOURNAL),
                grading="exact_kind_location_six_role_multisets_before_and_after_typed_projection",
                prior_graph=False, issued=False)


def cases():
    ensure(ctx.read(STUDY) == pin(), "V implementation drift")
    out = {}
    with closing(sg.readonly()) as db:
        ensure(sg.logical_sha(db) == ctx.gate.SOURCE_SHA, "Source graph drift")
        for rec in ctx.read(panel.V)["entries"]:
            row = sg.get_clause(db, rec["unit_id"])
            ensure(all(rec[k] == row[k] for k in ("source_id", "body_sha256", "doc_version_id", "file_sha256")),
                   "V source mismatch")
            out[rec["id"]] = ctx.case(db, row)
    ensure(len(out) == 9, "Incomplete sample")
    return out


def lock_program():
    if not STUDY.exists():
        ensure(not any(p.exists() for p in (CONTEXT, JOURNAL, REFERENCE, FIRST, SECOND, FIRST_LOCK, CHECK_LOCK)),
               "Late study registration")
    ctx.freeze(STUDY, pin())
    ctx.freeze(CONTEXT, cases())
    print(sg.file_sha(STUDY), sg.file_sha(CONTEXT))


def control_jobs(sources, raw):
    """No probes or prelabels. Evaluate the raw disclosures at two granularities."""
    work, mapping = [], {}
    for sid, c in sources.items():
        rows = inspect.items(sid, raw, {sid: {}})
        if not rows:
            continue
        body = ctx.material(c)
        body["待核条目"] = [dict(id=k, **v) for k, v in sorted(rows.items())]
        work.append(task.request(sid, "inspect", task.JUDGE, body, min(4800, 820 + 240 * len(rows))))
        record = raw["replies"]["whole"][sid]
        groups = focus.forms(sid, record, {}, [])
        for letter, group in zip("AB", groups, strict=True):
            if not group:
                continue
            uid = sid + "/" + letter
            mapping[uid] = [k for k, _ in group]
            data = {"T": c["T"]["span"][2], "题目": [dict(id=i, **v) for i, (_, v) in enumerate(group, 1)]}
            work.append(task.request(uid, "inspect", focus.PROMPT, data, 360 + 205 * len(group)))
    return work, mapping


def prepare(second, freeze=False):
    prior, extra, _ = focus.prepare()
    for p, h in review.FROZEN.items():
        ensure(sg.file_sha(p) == h, "Prior journals changed")
    with closing(sg.readonly(focus.JOURNAL)) as ref:
        focus.check(ref, prior, extra)
    before = prior + extra
    sources = cases()
    ensure(ctx.read(CONTEXT) == sources, "V context changed")
    dep = dict(reference=sg.file_sha(REFERENCE), study=sg.file_sha(STUDY), packets=sg.file_sha(CONTEXT))
    jobs = [j for j in task.plan(sources) if j["step"] != "alone"]
    manifest = task.manifest(jobs, dep)
    if freeze and not second and not FIRST_LOCK.exists():
        ensure(not JOURNAL.exists() and not FIRST.exists(), "Refuse late lock")
        ctx.freeze(FIRST_LOCK, manifest)
    ensure(ctx.read(FIRST_LOCK) == manifest, "First V stage changed")
    if not second:
        return before, jobs, FIRST_LOCK, FIRST, {}
    with closing(sg.readonly(JOURNAL)) as db:
        ensure(run.snapshot(db, jobs, FIRST_LOCK) == ctx.read(FIRST), "V archive changed")
        before += jobs
        if freeze and not CHECK_LOCK.exists():
            run.verified(db, before)
            ensure(not SECOND.exists(), "Refuse late check lock")
    more, mapping = control_jobs(sources, ctx.read(FIRST))
    lock = task.manifest(more, dict(dep, first=sg.file_sha(FIRST), mapping=sg.digest(sg.pack(mapping))))
    if freeze:
        ctx.freeze(CHECK_LOCK, lock)
    ensure(ctx.read(CHECK_LOCK) == lock, "Changed review")
    return before, more, CHECK_LOCK, SECOND, mapping


def cumulative(db, before, jobs, complete):
    sg.check_db(db)
    records = run.verified(db, before + jobs, complete=complete)
    with closing(sg.readonly(focus.JOURNAL)) as ref:
        ids = {x["id"] for x in ref.execute("SELECT * FROM calls")}
        for key, value in run.verified(ref, [x for x in before if x["id"] in ids]).items():
            ensure(records.get(key) == value, "Journal ancestry changed")
    return run.flash.totals(db)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--review", action="store_true")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--pin", action="store_true")
    g.add_argument("--freeze", action="store_true")
    g.add_argument("--live", action="store_true")
    args = p.parse_args()
    if os.name != "nt":
        os.umask(0o077)
    if args.pin:
        lock_program()
        return
    before, jobs, lock, output, mapping = prepare(args.review, args.freeze)
    print(lock.name, sg.file_sha(lock), len(jobs), flush=True)
    if args.freeze:
        return
    if args.live:
        with run.batch.exclusive(ROOT / "run.lock"):
            if not JOURNAL.exists():
                ensure(not any(p.exists() for p in (FIRST, SECOND, CHECK_LOCK)), "Missing journal")
                with closing(sg.readonly(focus.JOURNAL)) as ref, closing(sqlite3.connect(JOURNAL)) as new:
                    ref.backup(new)
            with closing(run.flash.ledger(JOURNAL)) as db:
                cumulative(db, before, jobs, False)
                try:
                    run.asyncio.run(run.live(db, jobs, before))
                except run.flash.Stopped as exc:
                    raise SystemExit(f"Stopped {exc} at {run.flash.totals(db)}") from None
    with closing(sg.readonly(JOURNAL)) as db:
        if not args.review and CHECK_LOCK.exists():
            origin, last, *_ = prepare(True)
            paid, held = cumulative(db, origin, last, SECOND.exists())
        else:
            paid, held = cumulative(db, before, jobs, True)
        out = run.snapshot(db, jobs, lock)
        ctx.freeze(output, out)
        print(sg.file_sha(output), "spent", paid / task.SCALE, "held", held)


if __name__ == "__main__":
    main()
