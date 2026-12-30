"""Sequential, blinded HTTP runs against isolated Git exports. Each request has a one-use journal."""

import argparse
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import time

from .field_protocol import ARMS, ORDER, WORK, fixed, instruments
from .link_regression import check_health, development_client
from .paired_run import calls
from .protocol import ROOT, check, fingerprint, load, now, pack, sha
from .run import api, observe, record_turn


def digest(directory):
    return {
        p.relative_to(directory).as_posix(): sha(p.read_text("utf8"))
        for p in directory.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }


@contextmanager
def snapshot(cfg, arm, work):
    """One block per process. Source, templates and serving dependencies all come from that Git export."""
    commit = cfg["commits"][arm]
    check(not any(m == "qa_dev" or m.startswith("qa_dev.") for m in sys.modules), "Start a fresh process")
    tree = (
        subprocess.check_output(["git", "rev-parse", commit + ":scripts/qa_dev"], cwd=ROOT).decode().strip()
    )
    check(tree == cfg["tree"][arm], "Unexpected Git object")
    with TemporaryDirectory(dir=work) as tmp:
        folder = Path(tmp)
        raw = subprocess.check_output(["git", "archive", "--format=tar", commit, "--", "scripts"], cwd=ROOT)
        with tarfile.open(fileobj=io.BytesIO(raw)) as source:
            source.extractall(
                folder, members=[m for m in source if not m.name.startswith("scripts/qa_eval")], filter="data"
            )
        for name in ("data", "docs"):
            (folder / name).symlink_to(ROOT / name, target_is_directory=True)
        sys.path.insert(0, str(folder / "scripts"))
        try:
            import qa_dev

            base = folder / "scripts/qa_dev"
            check(Path(qa_dev.__file__).parent == base and digest(base) == cfg["code"][arm], "Wrong service")
            yield base
        finally:
            sys.path.pop(0)


def log_row(stream, data):
    from .paired_data import PRIVATE

    s = pack(data)
    check(not PRIVATE.search(s), "Private session data in response")
    stream.write(s + "\n")
    stream.flush()
    os.fsync(stream.fileno())


def filename(directory, arm, part):
    return directory / (arm + "-" + part + ".jsonl")


def spent_before(work, index, lock):
    used = {k: 0 for k in ARMS}
    for arm, part in ORDER[:index]:
        data = [json.loads(line) for line in filename(work, arm, part).read_bytes().splitlines()]
        check(
            data[0]["lock"] == fingerprint(lock)
            and data[-1]["kind"] == "end"
            and data[-1]["sessions"] == len(data) - 2,
            "Earlier work not complete",
        )
        used[arm] += data[-1]["calls"]
    return used[ORDER[index][0]]


def capture(client, token, n, message, observed, history):
    """Keep a digest of the business state, never its private session handle."""
    start = time.monotonic()
    try:
        t = record_turn(client, token, n, message, observed)
    except Exception as exc:
        t = dict(
            status="transport_error",
            decision=dict(action="error", reason="transport_error", partial=False),
            runtime={},
            answer="",
            citations=[],
            retrieval=observed.copy(),
            paths=[],
            history_ok=False,
            ms=round((time.monotonic() - start) * 1000, 2),
            failure=type(exc).__name__,
        )
    try:
        current = api(client, "GET", "/sessions/current", token)
        last = current["history"][-1]
        ctx = current["context"]
        t["history_ok"] &= (
            current["revision"] == n
            and last["answer"] == t["answer"]
            and last["revision"] == n
            and all(
                prev["message"] == m and prev["answer"] == answer and prev["revision"] == j
                for j, (prev, (m, answer)) in enumerate(zip(current["history"][:-1], history, strict=True), 1)
            )
        )
        if t["history_ok"]:
            t.update(
                {
                    k: last[k]
                    for k in (
                        "breakdown",
                        "search",
                        "link_release",
                        "coverage",
                        "document_info",
                        "candidate_only",
                        "source_variants",
                        "interrupted_ms",
                        "comparison",
                    )
                    if k in last
                }
            )
            t["context"] = dict(
                state=fingerprint(ctx),
                pending=bool(ctx.get("pending") or ctx.get("clarification")),
                refs=len(ctx.get("refs") or {}),
                topic=ctx.get("topic"),
            )
    except Exception as exc:
        t["history_ok"] = False
        t["history_error"] = type(exc).__name__
    return t


def run(client, index, root, cfg, arm, part, tasks, lock, health, spent):
    output = root / "runs"
    journal = root / "journal"
    output.mkdir(exist_ok=True)
    journal.mkdir(exist_ok=True)
    observed = {}
    code = cfg["code"][arm]
    name = filename(output, arm, part)
    with name.open("x", encoding="utf8", newline="\n") as stream, observe(index, observed):
        log_row(
            stream,
            dict(
                kind="start",
                started=now(),
                arm=arm,
                part=part,
                code=fingerprint(code),
                health=health,
                lock=fingerprint(lock),
                commit=cfg["commits"][arm],
                requests=fingerprint(tasks),
            ),
        )
        used = 0
        for task in tasks:
            token = api(client, "POST", "/sessions")["token"]
            turns = []
            history = []
            try:
                for n, message in enumerate(task["messages"], 1):
                    check(spent + used + 9 <= cfg["budget"], "Call budget exhausted")
                    with (journal / f"{arm}-{task['key']}-{n}.jsonl").open(
                        "x", encoding="utf8", newline="\n"
                    ) as trace:
                        log_row(trace, dict(at=now(), request=fingerprint([task, n])))
                        turn = capture(client, token, n, message, observed, history)
                        log_row(trace, turn)
                    used += calls(turn)
                    turns.append(turn)
                    history.append((message, turn["answer"]))
            finally:
                api(client, "DELETE", "/sessions/current", token)
            log_row(stream, dict(key=task["key"], request_sha256=fingerprint(task), turns=turns, ended=now()))
            print(arm, part, task["key"], len(turns), spent + used, flush=True)
        check(health == api(client, "GET", "/health"), "Runtime drift")
        log_row(stream, dict(kind="end", finished=now(), sessions=len(tasks), calls=used))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=WORK)
    parser.add_argument("--probe", choices=ARMS)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--lock")
    parser.add_argument("--block", type=int, choices=range(len(ORDER)))
    args = parser.parse_args()
    os.umask(0o077)
    root = args.work.resolve()
    cfg = fixed(root)
    if args.probe:
        check(not args.live and args.block is None, "No live work during probe")
        arm = args.probe
    else:
        check(args.live and args.block is not None, "Specify block and explicitly enable live requests")
        arm, part = ORDER[args.block]
        lock, parts = load(root / "lock.json"), load(root / "blind.json")
        check(
            args.lock == fingerprint(lock)
            and lock["freeze"] == fingerprint(cfg)
            and lock["instruments"] == instruments()
            and lock["blind"] == fingerprint(parts)
            and lock["order"] == [list(p) for p in ORDER],
            "Study lock changed",
        )
        check(not filename(root / "runs", arm, part).exists(), "No second draw")
        spent = spent_before(root / "runs", args.block, lock)
    with snapshot(cfg, arm, root) as base, development_client() as (client, index):
        health = api(client, "GET", "/health")
        check_health(health, False)
        check(health == cfg["runtime"], "Unexpected graph, policy or model")
        print(arm, health["chat_model"], health["clauses"], fingerprint(digest(base)), flush=True)
        if args.live:
            run(client, index, root, cfg, arm, part, parts[part], lock, health, spent)
        check(digest(base) == cfg["code"][arm], "Code drift")


if __name__ == "__main__":
    main()
