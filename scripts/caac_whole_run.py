"""Two-stage bounded driver. Replay is offline. All paid work shares one journal."""
import argparse
import asyncio
from collections import Counter
from contextlib import closing
import json
import os
import re
import time

import httpx
import caac_whole_tasks as task
import caac_whole_probes as probes
from caac_whole_tasks import (batch, flash, sg, ctx, ensure, ROOT, PLAN, LEDGER, INSPECT,
                              RAW, REVIEWS, CAP, SCALE, URLS, fee, reserve)

PROBES = ROOT / "预设复核题.json"


def credentials(providers):
    out = {}
    if "qwen" in providers:
        from dotenv import dotenv_values
        cfg = dotenv_values(sg.ROOT / ".env", interpolate=False)

        def setting(k):
            return os.environ.get(k) or cfg.get(k) or ""
        key = setting("DASHSCOPE_API_KEY")
        ensure(setting("DASHSCOPE_BASE_URL").rstrip("/") + "/chat/completions" == URLS["qwen"]
               and setting("CHAT_MODEL") == "qwen-plus"
               and re.fullmatch(r"sk-[A-Za-z0-9_-]{16,150}", key), "Check Qwen configuration")
        out["qwen"] = key
    if "deepseek" in providers:
        out["deepseek"] = flash.credential()
    return out


def usage_cost(job, usage):
    model = usage["model"]
    family = "flash" if job["provider"] == "deepseek" else "qwen-plus"
    ensure(type(model) is str and family in model.lower() and
           type(usage["finish"]) is str, "Unexpected model")
    return fee(job["provider"], usage["input"], usage["output"], usage["hits"])


def record(row, job):
    ensure(row["state"] == "success" and row["http"] == 200 and row["id"] == job["id"] and
           row["sample"] == job["sid"] and row["step"] == job["step"] and row["reserved"] == 0,
           "Unresolved or unbound request")
    u = json.loads(row["usage"])
    ensure(row["spent"] == usage_cost(job, u) and isinstance(row["reply"], str)
           and row["spent"] <= reserve(job), "Usage or reservation mismatch")
    return dict(id=job["id"], usage=u, spent=row["spent"], text=row["reply"])


def verified(db, jobs, *, complete=True):
    by_id = {j["id"]: j for j in jobs}
    seen = {}
    for row in db.execute("SELECT * FROM calls ORDER BY step,sample"):
        ensure(row["id"] in by_id, "Unregistered paid call")
        job = by_id[row["id"]]
        seen[row["id"]] = record(row, job)
    if complete:
        ensure(set(seen) == set(by_id), "Missing replies")
    paid, held = flash.totals(db)
    ensure(not held and paid <= CAP and paid == sum(r["spent"] for r in seen.values()), "Budget mismatch")
    return seen


def allowance(db, job, now):
    n, m = batch.estimate(job["body"])
    ensure(n + m <= 60000, "Context too large")
    p = job["provider"]
    paid, held = flash.totals(db)
    active = db.execute("SELECT 1 FROM calls WHERE state='sending'").fetchone()
    if paid + held + reserve(job) > CAP:
        if active:
            return .4
        raise flash.Stopped("dispatch_cap")
    recent = [r for r in db.execute("SELECT * FROM calls WHERE start>? ORDER BY start", (now - 60,))
              if task.STEPS[r["step"]] == p]
    tokens = sum((u["input"] + u["output"] if (u := json.loads(r["usage"] or "null")) else 16000)
                 for r in recent)
    wait = max(0, recent[-1]["start"] + 3 - now) if recent else 0
    if recent and (len(recent) >= 20 or tokens + n + m > 60000):
        wait = max(wait, .5)
    return wait


async def execute(db, job, client, key, begin):
    amount = reserve(job)
    with db:
        db.execute("INSERT INTO calls(id,sample,step,state,start,reserved,spent) VALUES(?,?,?,'sending',?,?,0)",
                   (job["id"], job["sid"], job["step"], begin, amount))
    state, reply, usage, code, rid, paid, held = "unknown", None, None, None, None, 0, amount
    try:
        res = await client.post(URLS[job["provider"]], json=job["body"],
                                headers={"Authorization": "Bearer " + key})
        code = res.status_code
        ensure(key.encode() not in res.content, "Unexpected reflection")
        if code == 200:
            obj = res.json()
            c, u = obj["choices"][0], obj["usage"]
            txt = c["message"]["content"]
            info = dict(model=obj["model"], finish=c["finish_reason"], input=u["prompt_tokens"],
                        output=u["completion_tokens"], hits=u.get("prompt_cache_hit_tokens", 0))
            total = usage_cost(job, info)
            ident = str(obj.get("id", ""))
            ensure(isinstance(txt, str) and key not in sg.pack([info, txt, ident]), "Bad response")
            state, paid, held = "success", total, 0
            reply, usage, rid = txt, sg.pack(info), ident
        elif 400 <= code < 500:
            state, held = "http_" + str(code), 0
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        pass
    with db:
        db.execute("""UPDATE calls SET state=?,http=?,spent=?,reserved=?,elapsed=?,reply=?,usage=?,
                      response_id=? WHERE id=?""", (state, code, paid, held, round(time.time() - begin, 3),
                                                   reply, usage, rid, job["id"]))
    if state != "success" or paid > amount:
        raise flash.Stopped(state if state != "success" else "fee_exceeded_reservation")


async def dispatch(db, jobs, keys, client):
    queues = {p: iter([j for j in jobs if p == j["provider"]]) for p in keys}
    paused = []

    async def worker(p):
        for j in queues[p]:
            try:
                while not paused:
                    now = time.time()
                    delay = allowance(db, j, now)
                    if delay:
                        await asyncio.sleep(delay)
                    else:
                        await execute(db, j, client, keys[p], now)
                        print(j["sid"], j["step"], *flash.totals(db), flush=True)
                        break
                if paused:
                    return
            except flash.Stopped as exc:
                paused.append(str(exc))
                return

    await asyncio.gather(*(worker(p) for p in keys for _ in range(2)))
    if paused:
        raise flash.Stopped(paused[0])


async def live(db, jobs, before):
    existing = verified(db, before + jobs, complete=False)
    pending = [j for j in jobs if j["id"] not in existing]
    if not pending:
        return
    keys = credentials({j["provider"] for j in pending})
    async with httpx.AsyncClient(timeout=httpx.Timeout(125, connect=12), trust_env=False,
                                 follow_redirects=False) as client:
        await dispatch(db, pending, keys, client)


def snapshot(db, jobs, lock):
    packets = {}
    for job in jobs:
        row = db.execute("SELECT * FROM calls WHERE id=?", (job["id"],)).fetchone()
        ensure(row is not None, "Missing payment record")
        packets.setdefault(job["step"], {})[job["sid"]] = record(row, job)
    values = [v for x in packets.values() for v in x.values()]
    return dict(lock=sg.file_sha(lock), replies=packets, calls=len(jobs),
                tokens={k: sum(v["usage"][k] for v in values) for k in ("input", "output", "hits")},
                paid=sum(v["spent"] for v in values),
                models=dict(Counter(v["usage"]["model"] for v in values)))


def prepare(review, freeze=False):
    cases = task.inputs()
    data = probes.questions(cases)
    if freeze and not review and not PLAN.exists():
        ensure(not LEDGER.exists() and not RAW.exists(), "Refuse to pre-register retrospectively")
        ctx.freeze(PROBES, data)
    ensure(ctx.read(PROBES) == data, "Pre-test mismatch")
    initial = task.plan(cases)
    initial_lock = task.manifest(initial, {"controls": sg.file_sha(PROBES)})
    if not review:
        if freeze:
            ctx.freeze(PLAN, initial_lock)
        ensure(ctx.read(PLAN) == initial_lock, "Request changed")
        return [], initial, PLAN, RAW
    ensure(ctx.read(PLAN) == initial_lock, "Changed first stage")
    with closing(sg.readonly(LEDGER)) as db:
        ensure(snapshot(db, initial, PLAN) == ctx.read(RAW), "First stage reply changed")
        if freeze and not INSPECT.exists():
            verified(db, initial)
            ensure(not REVIEWS.exists(), "Cannot relock paid work")
    import caac_whole_inspect as inspect
    jobs = inspect.plan(cases, ctx.read(RAW), data)
    lock = task.manifest(jobs, inspect.dependencies())
    if freeze:
        ctx.freeze(INSPECT, lock)
    ensure(ctx.read(INSPECT) == lock, "Review request changed")
    return initial, jobs, INSPECT, REVIEWS


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--review", action="store_true")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--freeze", action="store_true")
    group.add_argument("--live", action="store_true")
    args = p.parse_args()
    if os.name != "nt":
        os.umask(0o077)
    before, jobs, lock, output = prepare(args.review, args.freeze)
    print(lock.name, sg.file_sha(lock), len(jobs), flush=True)
    if args.freeze:
        return
    if args.live:
        with batch.exclusive(ROOT / "run.lock"):
            ensure(LEDGER.exists() or not any(p.exists() for p in (RAW, INSPECT, REVIEWS)),
                   "Do not redispatch without the original journal")
            with closing(flash.ledger(LEDGER)) as db:
                try:
                    asyncio.run(live(db, jobs, before))
                except flash.Stopped as exc:
                    raise SystemExit(f"Stopped: {exc}  paid/held={flash.totals(db)}") from None
    with closing(sg.readonly(LEDGER)) as db:
        sg.check_db(db)
        if not args.review and INSPECT.exists():
            earlier, later, _, _ = prepare(True)
            verified(db, earlier + later, complete=REVIEWS.exists())
        else:
            verified(db, before + jobs)
        result = snapshot(db, jobs, lock)
        ctx.freeze(output, result)
        print({k: v for k, v in result.items() if k != "replies"})
        print(sg.file_sha(output), "cumulative yuan", flash.totals(db)[0] / SCALE)


if __name__ == "__main__":
    main()
