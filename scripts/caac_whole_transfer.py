"""Prospective transfer after V. The first 194 calls are preserved in a cumulative budget journal."""
import argparse
from contextlib import closing
import os
import sqlite3

import caac_whole_holdout as previous
import caac_whole_transfer_panel as panel
from caac_whole_validation import ctx, sg, ensure, ROOT, task, run
import caac_whole_validation as old

PANEL_SHA = "ff3c9fdeca2e0d8b91ca08eeb2faf402a355679e609f37aebeade777656d50a7"
STUDY = ROOT / "迁移程序锁.json"
CONTEXT = ROOT / "迁移验证上下文.json"
LOCK = ROOT / "迁移抽取请求锁.json"
JOURNAL = ROOT / "最终累计账本.sqlite3"
RAW = ROOT / "迁移抽取原始回放.json"
REVIEW = ROOT / "迁移复核请求锁.json"
SECOND = ROOT / "迁移复核原始回放.json"
LABELS = ctx.DOC / "40-迁移检查参考预标注.json"


def pin():
    ensure(sg.file_sha(panel.DEST) == PANEL_SHA and ctx.read(old.STUDY) == old.pin(), "Study drift")
    ensure(sg.file_sha(previous.TRIAL) == "843b9691ee514ae07b76310a1104dfbb64e70a8757cebbc4bc2e0b981be29606",
           "Isolated trial changed")
    return dict(panel=PANEL_SHA, previous=sg.file_sha(old.STUDY), source=ctx.gate.SOURCE_SHA, cap=task.CAP,
                extra={s:sg.file_sha(sg.ROOT/"scripts"/("caac_whole_"+s+".py")) for s in
                       ("structure","transfer","transfer_panel","holdout","metrics")},
                measure="exact_kind_focus_six_roles_report_empty_separately", no_prior_candidates=True)


def sources():
    ensure(ctx.read(STUDY) == pin(), "Changed transfer program")
    out = {}
    with closing(sg.readonly()) as db:
        ensure(sg.logical_sha(db) == ctx.gate.SOURCE_SHA, "Source graph changed")
        for x in ctx.read(panel.DEST)["entries"]:
            row = sg.get_clause(db,x["unit_id"])
            ensure(all(row[k] == x[k] for k in ("source_id","body_sha256","doc_version_id","file_sha256")),
                   "Sample identity")
            out[x["id"]] = ctx.case(db,row)
    ensure(len(out) == 6, "Incomplete transfer sample")
    return out


def register():
    if not STUDY.exists():
        ensure(not any(p.exists() for p in (JOURNAL, RAW, SECOND, CONTEXT, LABELS, LOCK, REVIEW)), "Late pin")
    ctx.freeze(STUDY, pin())
    ctx.freeze(CONTEXT, sources())
    print(sg.file_sha(STUDY), sg.file_sha(CONTEXT))


def prepare(check, freeze=False):
    for p, digest in previous.SEALS.items():
        ensure(sg.file_sha(p) == digest, "Cumulative chain changed")
    prior, extra, *_ = old.prepare(True)
    with closing(sg.readonly(old.JOURNAL)) as db:
        old.cumulative(db, prior, extra, True)
    before = prior + extra
    cases = sources()
    ensure(cases == ctx.read(CONTEXT), "Context drift")
    dep = dict(program=sg.file_sha(STUDY), packets=sg.file_sha(CONTEXT), reference=sg.file_sha(LABELS))
    jobs = [j for j in task.plan(cases) if j["step"] != "alone"]
    manifest = task.manifest(jobs, dep)
    if freeze and not check and not LOCK.exists():
        ensure(not JOURNAL.exists() and not RAW.exists(), "Request replay forbidden")
        ctx.freeze(LOCK, manifest)
    ensure(ctx.read(LOCK) == manifest, "Dispatch identity changed")
    if not check:
        return before, jobs, LOCK, RAW, {}
    with closing(sg.readonly(JOURNAL)) as db:
        raw = run.snapshot(db, jobs, LOCK)
        ensure(raw == ctx.read(RAW), "Extraction changed")
        before += jobs
        if freeze and not REVIEW.exists():
            run.verified(db, before)
            ensure(not SECOND.exists(), "Late review registration")
    checks, mapping = old.control_jobs(cases, raw)
    meta = task.manifest(checks, dict(dep, first=sg.file_sha(RAW), assignment=sg.digest(sg.pack(mapping))))
    if freeze:
        ctx.freeze(REVIEW, meta)
    ensure(meta == ctx.read(REVIEW), "Review plan changed")
    return before, checks, REVIEW, SECOND, mapping


def verify(db, before, jobs, complete):
    sg.check_db(db)
    data = run.verified(db, before + jobs, complete=complete)
    with closing(sg.readonly(old.JOURNAL)) as source:
        ids = {row[0] for row in source.execute("SELECT id FROM calls")}
        for k, obj in run.verified(source, [j for j in before if j["id"] in ids]).items():
            ensure(data.get(k) == obj, "Older dispatch changed")
    return run.flash.totals(db)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--pin", action="store_true")
    g.add_argument("--freeze", action="store_true")
    g.add_argument("--live", action="store_true")
    p.add_argument("--review", action="store_true")
    args = p.parse_args()
    if os.name != "nt":
        os.umask(0o077)
    if args.pin:
        register()
        return
    before, jobs, lock, output, mapping = prepare(args.review, args.freeze)
    print(lock.name, len(jobs), sg.file_sha(lock), flush=True)
    if args.freeze:
        return
    if args.live:
        with run.batch.exclusive(ROOT/"run.lock"):
            if not JOURNAL.exists():
                ensure(not any(p.exists() for p in (RAW, SECOND, REVIEW)), "Lost journal")
                with closing(sg.readonly(old.JOURNAL)) as ref, closing(sqlite3.connect(JOURNAL)) as new:
                    ref.backup(new)
            with closing(run.flash.ledger(JOURNAL)) as db:
                verify(db, before, jobs, False)
                try:
                    run.asyncio.run(run.live(db, jobs, before))
                except run.flash.Stopped as exc:
                    raise SystemExit(f"Stopped {exc} at {run.flash.totals(db)}") from None
    with closing(sg.readonly(JOURNAL)) as db:
        if not args.review and REVIEW.exists():
            prev, last, *_ = prepare(True)
            paid, held = verify(db, prev, last, SECOND.exists())
        else:
            paid, held = verify(db, before, jobs, True)
        snap = run.snapshot(db, jobs, lock)
        ctx.freeze(output, snap)
        print(sg.file_sha(output), "paid", paid/task.SCALE, "held", held)


if __name__ == "__main__":
    main()
