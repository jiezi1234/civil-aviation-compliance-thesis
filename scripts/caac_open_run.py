"""Run the 24 frozen requests in a new ledger. No network unless explicitly run with --live."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
import json
import os

import httpx

import caac_open_pilot as pilot
from caac_open_pilot import sg, ox, ensure, file_sha, read, pack

flash = pilot.direct.flash
batch = pilot.direct.batch
LOCK = sg.OUT / "开放关联请求锁.json"
LEDGER = sg.OUT / "open-roles.sqlite3"
REPLIES = sg.OUT / "重新关联结果.json"
STEP = "open_assignment_v1"
CAP = 20_000_000  # 0.20 yuan estimated dispatch cap for this isolated study only
INPUT_PIN = "0f575367c18d193f23f88737eddf9ed1bd927de25b21faff441f3079acd07f18"


def jobs():
    ensure(file_sha(pilot.INPUT) == INPUT_PIN, "Open pilot changed")
    data = read(pilot.INPUT)
    ensure(data["prompt_sha"] == ox.digest(ox.PROMPT) and data["snapshot"] == sg.SNAPSHOT, "Prompt changed")
    result = {}
    with closing(sg.readonly()) as db:
        for sid, pair in data["samples"].items():
            p = pair["packet"]
            src = sg.get_clause(db, p["source"]["unit_id"])
            ensure(all(src[k] == v for k, v in p["source"].items()) and p["text"] == src["body_text"]
                   and ox.request_id(p) == pair["request_id"], "Changed source")
            payload = flash.payload(ox.messages(p), 2400)
            result[sid] = (pair, payload)
    ensure(len(result) == 24, "Incomplete panel")
    return result


def manifest(plan):
    return dict(version=1, model=flash.MODEL, cap=CAP, input_sha=INPUT_PIN, step=STEP,
                program={path.name: file_sha(path) for path in (sg.ROOT / "scripts" / name for name in
                         ("caac_open_run.py", "caac_open_extract.py", "caac_open_pilot.py",
                          "caac_open_eval.py", "caac_source_graph.py", "caac_batch.py", "caac_flash.py"))},
                keys={s: batch.fingerprint([flash.URL, s, STEP, v]) for s, (_, v) in plan.items()})


def freeze(plan):
    draft = manifest(plan)
    if LOCK.exists():
        ensure(draft == read(LOCK), "Use a different study for changed requests")
    else:
        ensure(not LEDGER.exists(), "Refuse to lock after dispatch")
        sg.save(LOCK, draft)
    print(len(plan), file_sha(LOCK))


async def execute(plan, db, session):
    expected = manifest(plan)
    ensure(expected == read(LOCK), "Lock changed")
    data = {}
    for sid, (req, body) in plan.items():
        raw, usage, key = await session.ask(sid, STEP, body)
        ensure(key == expected["keys"][sid] and sum(flash.totals(db)) <= CAP, "Ledger mismatch")
        try:
            reply = ox.decode(req["packet"], raw, req["request_id"], usage["finish"])
        except (ValueError, TypeError, RecursionError) as exc:
            reply = dict(request_id=req["request_id"], events=[], rejected=[dict(reason=type(exc).__name__)],
                         skipped=[], accounted=False, review_status="pending")
        data[sid] = reply
        if session.client:
            print(sid, usage["finish"], len(reply["events"]), flash.totals(db), flush=True)
    ensure({r[0] for r in db.execute("SELECT id FROM calls")} == set(expected["keys"].values()), "Ledger drift")
    return dict(input_sha=INPUT_PIN, lock_sha=file_sha(LOCK), samples=data, usage=flash.summary(db),
                status="pending", approved=0)


async def run(plan, live):
    ensure(manifest(plan) == read(LOCK), "Missing freeze")
    old = flash.LIMIT
    flash.LIMIT = CAP
    try:
        if live:
            if os.name != "nt":
                os.umask(0o077)
            token = flash.credential()
            with batch.exclusive(sg.OUT / "open.lock"), closing(flash.ledger(LEDGER)) as db:
                async with httpx.AsyncClient(timeout=httpx.Timeout(110, connect=12), trust_env=False,
                                             follow_redirects=False) as client:
                    result = await execute(plan, db, flash.Session(db, client, token))
        else:
            with closing(sg.readonly(LEDGER)) as db:
                result = await execute(plan, db, flash.Session(db))
        sg.save(REPLIES, result)
        print(pack(result["usage"]))
    finally:
        flash.LIMIT = old


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_mutually_exclusive_group()
    command.add_argument("--freeze", action="store_true")
    command.add_argument("--live", action="store_true")
    args = parser.parse_args()
    plan = jobs()
    if args.freeze:
        freeze(plan)
    else:
        asyncio.run(run(plan, args.live))
