"""Resumable asynchronous development run. Default invocation validates the plan offline."""
import argparse
import asyncio
from collections import Counter
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
import time

import httpx
import caac_prompt_pilot as p

OUT = p.DATA / "batch-dev-v1"
DB = OUT / "run.sqlite3"
MODEL = "qwen-plus"
PROMPT_SHA = "bbdc152ba836ddd69139dab914d625087a249d5c48953657c987cdacf32beb88"
ARCHIVE_SHA = "fdf09ee25b8d6f30c85c88d78b6c961bf08bba2cc112f88e601f0e5f8019a3f8"
VERSION = "beijing-nonthinking-2026-12-16-v1"
SCALE = 10_000_000     # budget in 1e-7 CNY, 0.8/2 CNY per million tokens
LIMIT = SCALE
MAX_OUTPUT = 1800
OPTIONS = dict(model=MODEL, temperature=0, max_tokens=MAX_OUTPUT,
               response_format={"type":"json_object"}, enable_thinking=False)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",",":"), allow_nan=False)


def fingerprint(obj):
    raw = json.dumps(obj, ensure_ascii=False, separators=(",",":"), sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def task_key(job):
    return fingerprint([VERSION, "articles-v1-2026-12-15", job["targets"], job["context_only"],
                        p.route(job), PROMPT_SHA, OPTIONS, p.BASE_URL])


def request(job, step, extra):
    body = dict(OPTIONS, messages=p.messages(job, step, **extra))
    return fingerprint([task_key(job), step, body]), body


def cost(n_in, n_out):
    return n_in * 8 + n_out * 20


def estimate(body):
    # Count unescaped UTF-8 bytes conservatively, plus template overhead.
    n = len(encode(body).encode()) + 512
    if n > 120_000:
        raise ValueError("Recheck input or pricing tier")
    return n, body["max_tokens"]


def load_plan():
    jobs, ids = p.load_jobs()
    if (p.sha(p.TEMPLATES.read_bytes()) != PROMPT_SHA or len(jobs) != 34 or len(ids) != 30 or
            len({task_key(j) for j in jobs}) != 34 or
            Counter(p.route(j) for j in jobs) != {"direct":5, "split":29}):
        raise ValueError("Unexpected development plan")
    return [(j, ids[j["targets"][0]["unit_id"]]) for j in jobs]


@contextmanager
def exclusive(path):
    # Prevent two live invocations from sharing the same run or RPM allowance.
    with open(path, "a+b") as f:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def ledger(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS jobs (
            task TEXT PRIMARY KEY, sample TEXT, label TEXT, state TEXT, record TEXT);
        CREATE TABLE IF NOT EXISTS calls (
            key TEXT, attempt INTEGER, task TEXT, step TEXT, state TEXT, started REAL,
            reserved INTEGER, spent INTEGER DEFAULT 0, tokens INTEGER, seconds REAL DEFAULT 0,
            http INTEGER, code TEXT, restart REAL DEFAULT 0, reply TEXT, usage TEXT,
            request_id TEXT, PRIMARY KEY(key,attempt));
    """)
    with db:
        db.execute("UPDATE calls SET state='unknown', code='interrupted' WHERE state='sending'")
    return db


def balances(db):
    return tuple(db.execute("SELECT coalesce(sum(spent),0), coalesce(sum(reserved),0) FROM calls").fetchone())


def archive(db, plan):
    # Only the retained parsed D21 response is available. Verify by replay, never label as new.
    path = p.OUT / "D21-v0.2.json"
    raw = path.read_bytes()
    if p.sha(raw) != ARCHIVE_SHA:
        raise ValueError("Changed D21 archive")
    old = json.loads(raw)
    job, = [j for j, s in plan if s == "D21"]
    if old["prompt_sha256"] != PROMPT_SHA or old["model"] != MODEL:
        raise ValueError("Incompatible archive")
    rounds = iter(old["rounds"])
    rows = []

    def replay(messages):
        r = next(rounds)
        body = dict(OPTIONS, messages=messages)
        key = fingerprint([task_key(job), r["step"], body])
        text = encode({"facts":p.stripped(r["items"])})
        rows.append((key, task_key(job), r["step"], text, encode(r["usage"])))
        return text, r["usage"]

    rebuilt = p.run_job(job, replay)
    if any(old[k] != v for k, v in rebuilt.items()):
        raise ValueError("D21 replay failed")
    with db:
        db.executemany("""INSERT OR IGNORE INTO calls
            (key,attempt,task,step,state,started,reserved,tokens,reply,usage)
            VALUES (?,0,?,?,'archive',0,0,0,?,?)""", rows)


def error_kind(status, code):
    if status in (401,402,403,404) or "insufficient_quota" in code or "allocationquota" in code:
        return "blocked"
    if status == 429:
        return "limited" if code in ("throttling.ratequota","throttling","rate_limit_exceeded",
                                     "throttling.ratequota.rpm","throttling.ratequota.tpm") else "blocked"
    if status >= 500 and code in ("serviceunavailable", "service_unavailable", "internalerror"):
        return "retry"
    if status in (400,413,422):
        return "invalid"
    return "unknown"


async def send(client, secret, body):
    try:
        res = await client.post(p.BASE_URL + "/chat/completions", json=body,
                                headers={"Authorization":"Bearer " + secret})
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        return dict(state="retry", code="connect")
    except httpx.HTTPError:
        return dict(state="unknown", code="transport")
    status = res.status_code
    if secret.encode() in res.content:
        return dict(state="unknown", code="unexpected_response")
    try:
        obj = res.json()
        if status != 200:
            code = str(obj.get("error", {}).get("code", "")).lower()
            retry = res.headers.get("Retry-After", "")
            delay = int(retry) if retry.isdecimal() else 0
            kind = error_kind(status, code)
            return dict(state=kind, http=status, code=code[:80] if code.isascii() else "other", delay=delay)
        choice, counters = obj["choices"][0], obj["usage"]
        use = dict(input=counters["prompt_tokens"], output=counters["completion_tokens"],
                   finish=choice["finish_reason"])
        text = choice["message"]["content"] or ""
        if not isinstance(text,str) or not all(type(use[k]) is int and use[k] >= 0 for k in ("input","output")):
            raise ValueError()
        return dict(state="success", http=status, usage=use, reply=text, request_id=str(obj.get("id","")))
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return dict(state="unknown", http=status, code="invalid_envelope")


class StopJob(Exception):
    pass


class Runner:
    def __init__(self, db, transport, *, budget=LIMIT, workers=2, rpm=20, tpm=60_000,
                 clock=time.time, sleep=asyncio.sleep):
        self.db, self.transport = db, transport
        self.budget = min(LIMIT, budget)
        self.workers, self.rpm, self.tpm = workers, rpm, tpm
        self.clock, self.sleep = clock, sleep
        self.active, self.pause, self.clean = 0, None, 0
        self.capacity = workers
        self.cooldown = db.execute("SELECT coalesce(max(restart),0) FROM calls WHERE state='limited'").fetchone()[0]

    def reserve(self, key, task, step, body):
        db = self.db
        last = db.execute("SELECT * FROM calls WHERE key=? ORDER BY attempt DESC LIMIT 1",(key,)).fetchone()
        if last and last["state"] in ("success","archive"):
            return last
        if self.pause:
            raise StopJob(self.pause)
        if last and last["state"] not in ("retry","limited"):
            raise StopJob(last["state"])
        attempt = last["attempt"] + 1 if last else 1
        if attempt > 4:
            raise StopJob("failed")
        n, m = estimate(body)
        if n+m > self.tpm:
            raise StopJob("input_too_large")
        now = self.clock()
        wait = max(self.cooldown, last["restart"] if last else 0) - now
        recent = db.execute("""SELECT started,tokens FROM calls
            WHERE started>? AND attempt>0 ORDER BY started""",(now-60,)).fetchall()
        if recent:
            wait = max(wait, recent[-1]["started"] + 60/self.rpm - now)
            if len(recent) >= self.rpm or sum(r["tokens"] for r in recent)+n+m > self.tpm:
                wait = max(wait, recent[0]["started"]+60-now)
        if self.active >= self.capacity:
            wait = max(wait, 0.25)
        if wait > 0:
            return float(wait)
        with db:
            db.execute("BEGIN IMMEDIATE")
            spent, held = balances(db)
            if spent+held+cost(n,m) > self.budget:
                if self.active:
                    return 0.25
                self.pause = "budget"
                raise StopJob("budget")
            db.execute("""INSERT INTO calls(key,attempt,task,step,state,started,reserved,tokens)
                          VALUES(?,?,?,?,'sending',?,?,?)""",(key,attempt,task,step,now,cost(n,m),n+m))
        return attempt

    def finish(self, key, attempt, out, seconds):
        state = out["state"]
        usage, spent, restart, tokens = out.get("usage"), 0, 0, None
        if state == "success":
            usage = dict(usage, seconds=seconds)
            spent, tokens = cost(usage["input"],usage["output"]), usage["input"]+usage["output"]
            self.clean += 1
            if self.clean >= 100 and self.capacity < self.workers:
                self.capacity += 1
                self.clean = 0
        else:
            self.clean = 0
        if state in ("retry","limited"):
            delay = max(out.get("delay",0), (5,15,45,45)[attempt-1])
            restart = self.clock()+delay+random.random()
            if state == "limited":
                self.capacity = max(1, self.capacity//2)
                self.cooldown = restart
            if attempt == 4:
                state = "failed"
        if state == "blocked":
            self.pause = state
        # Unknown delivery and ambiguous server-side processing keep their reservation.
        retain = state == "unknown" or (out.get("http") or 0) >= 500
        with self.db:
            self.db.execute("""UPDATE calls SET state=?,spent=?,reserved=reserved*?,seconds=?,http=?,
                code=?,restart=?,reply=?,usage=?,request_id=?,tokens=coalesce(?,tokens)
                WHERE key=? AND attempt=?""",
                (state,spent,int(retain),seconds,out.get("http"),out.get("code"),restart,out.get("reply"),
                 encode(usage) if usage else None,out.get("request_id"),tokens,key,attempt))
        spent, held = balances(self.db)
        if spent + held >= self.budget:
            self.pause = "budget"
        if state in ("unknown","invalid"):
            recent = self.db.execute("SELECT state FROM calls WHERE attempt>0 ORDER BY started DESC LIMIT 5").fetchall()
            if sum(r["state"] in ("unknown","invalid") for r in recent) >= 3:
                self.pause = "check_errors"

    async def call(self, job, step, extra):
        key, body = request(job,step,extra)
        while True:
            slot = self.reserve(key,task_key(job),step,body)
            if isinstance(slot, sqlite3.Row):
                return slot
            if isinstance(slot, float):
                await self.sleep(slot)
                continue
            self.active += 1
            started = self.clock()
            try:
                out = await self.transport(body)
                self.finish(key, slot, out, round(self.clock()-started,3))
            finally:
                self.active -= 1

    async def execute(self, job, sample):
        rec = dict(sample_id=sample,job_id=job["job_id"],route=p.route(job),rounds=[],
                   model=MODEL,prompt_sha256=PROMPT_SHA,review_status="pending")
        step, extra = rec["route"], {}
        if step == "hold":
            return dict(rec, state="held",issues=job["review"])
        while True:
            try:
                row = await self.call(job,step,extra)
            except StopJob as exc:
                return dict(rec,state=str(exc),issues=[str(exc)])
            usage = json.loads(row["usage"])
            items, issues = p.parse(job,row["reply"],step,extra.get("anchors"))
            rec["rounds"].append(dict(step=step,key=row["key"],origin=row["state"],usage=usage,
                                      items=items, issues=issues))
            if usage["finish"] != "stop":
                return dict(rec,state="incomplete",issues=["finish_"+str(usage["finish"])])
            if step == "split" and not issues:
                step, extra = "enrich",dict(anchors=p.stripped(items))
            elif issues and step != "review":
                step, extra = "review",dict(draft=p.stripped(items),issues=issues)
            else:
                rec.update(state="success",issues=issues)
                rec["checked"] = p.audit_final(job,rec)
                return rec

    async def run(self, plan):
        queue = iter(plan)
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO jobs(task,sample,label,state) VALUES(?,?,?,'pending')",
                                [(task_key(j),s,j["job_id"]) for j,s in plan])

        async def worker():
            for job,sample in queue:
                key = task_key(job)
                rec = await self.execute(job,sample)
                with self.db:
                    self.db.execute("UPDATE jobs SET state=?,record=? WHERE task=?",
                                    (rec["state"],encode(rec),key))
                print(sample,job["job_id"],rec["state"],len(rec["rounds"]),balances(self.db),flush=True)
        await asyncio.gather(*(worker() for _ in range(self.workers)))


def write_json(destination, obj):
    tmp = destination.with_suffix(".tmp")
    tmp.write_bytes((json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode())
    tmp.replace(destination)


def export(db, plan):
    records = []
    for job, sample in plan:
        row = db.execute("SELECT record FROM jobs WHERE task=?", (task_key(job),)).fetchone()
        if row and row[0]:
            records.append(json.loads(row[0]))
    calls = [dict(r) for r in db.execute("SELECT * FROM calls ORDER BY started,rowid")]
    for item in calls:
        if item["usage"]:
            item["usage"] = json.loads(item["usage"])
    live = [r for r in calls if r["attempt"] > 0]
    done = [r for r in live if r["state"] == "success"]
    spent, held = balances(db)
    stats = dict(planned=len(plan), records=len(records), samples=len(set(s for _,s in plan)),
                 states=dict(Counter(r["state"] for r in records)),attempts=len(live),
                 transport=dict(Counter(r["state"] for r in live)),archive=len(calls)-len(live),
                 input_tokens=sum(r["usage"]["input"] for r in done),
                 output_tokens=sum(r["usage"]["output"] for r in done),
                 estimated_yuan=spent/SCALE, reserved_yuan=held/SCALE, limit_yuan=LIMIT/SCALE,
                 elapsed_seconds=round(max((r["started"]+r["seconds"] for r in live),default=0)-
                                       min((r["started"] for r in live),default=0),3),
                 prompt_sha256=PROMPT_SHA,plan_sha256=p.PLAN_SHA)
    write_json(OUT/"任务记录.json",records)
    write_json(OUT/"请求明细.json",calls)
    write_json(OUT/"运行统计.json",stats)
    print(encode(stats),flush=True)
    # Keep the original ledger and exports intact. Rebuild the evidence-checked
    # view after every completed run, including cache-only resumptions.
    if len(records) == len(plan) and all(r["state"] == "success" for r in records):
        from caac_fact_guard import save
        print(encode(save(plan, records)), flush=True)


async def live(db, plan):
    from dotenv import dotenv_values
    config = dotenv_values(p.ROOT / ".env",interpolate=False)
    def setting(k):
        return os.environ.get(k) or config.get(k) or ""
    secret = setting("DASHSCOPE_API_KEY")
    if (not secret or setting("DASHSCOPE_BASE_URL").rstrip("/") != p.BASE_URL or
            setting("CHAT_MODEL") != MODEL):
        raise SystemExit("Check model, endpoint and credentials")
    archive(db,plan)
    async with httpx.AsyncClient(timeout=httpx.Timeout(100,connect=12),trust_env=False,
                                 follow_redirects=False) as client:
        runner = Runner(db, lambda body: send(client,secret,body))
        await runner.run(plan)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--live",action="store_true",help="Run/resume only the 34 pinned windows, 1 CNY limit")
    modes.add_argument("--export",action="store_true",help="Read existing run without model calls")
    args = parser.parse_args()
    plan = load_plan()
    if not args.live and not args.export:
        print("offline", len(plan), Counter(p.route(j) for j,_ in plan))
        return
    if args.export and not DB.is_file():
        raise SystemExit("Missing run")
    if os.name != "nt":
        os.umask(0o077)
    OUT.mkdir(exist_ok=True)
    with exclusive(OUT/"run.lock"), closing(ledger(DB)) as db:
        if args.live:
            asyncio.run(live(db,plan))
        export(db,plan)


if __name__ == "__main__":
    main()
