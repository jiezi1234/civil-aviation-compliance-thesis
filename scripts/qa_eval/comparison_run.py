"""Paired comparison study. Only questions cross the service boundary."""

import argparse
import os
from pathlib import Path

from qa_eval.link_regression import check_health, development_client
from qa_eval.protocol import ARCHIVE, ROOT, check, fingerprint, load, now, pack
from qa_eval.run import api, observe, record_turn
from qa_eval.scope_regression import source_hashes

REPORT = ARCHIVE.parent / "18-比较型问题"
SPEC = "1c54ef223d040ddfab36f2d51d5e698e7da4e9aa22e64e76c5bd3056f003898a"
WORK = ROOT / ".dev/qa-compare-18"


def messages(name="cases"):
    spec = load(REPORT / (name + ".json"))
    if name == "cases":
        check(fingerprint(spec) == SPEC, "Changed comparison questions")
    return [{"key": s["key"], "messages": s["messages"]} for s in spec["cases"]]


def lock(code, tasks):
    return fingerprint([code, tasks, Path(__file__).read_text("utf8")])


def collect(client, index, path, tasks):
    health = api(client, "GET", "/health")
    check_health(health, False)
    code = source_hashes()
    observed = {}
    with path.open("x", encoding="utf8", newline="\n") as stream, observe(index, observed):

        def append(item):
            stream.write(pack(item) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

        append(dict(kind="start", code=code, health=health, locked=fingerprint(tasks), started=now()))
        calls = 0
        for i, task in enumerate(tasks, 1):
            token = api(client, "POST", "/sessions")["token"]
            turns = []
            try:
                for n, message in enumerate(task["messages"], 1):
                    check(calls + 9 <= 450, "Inference budget")
                    t = record_turn(client, token, n, message, observed)
                    last = api(client, "GET", "/sessions/current", token)["history"][-1]
                    check(last["answer"] == t["answer"] and last["revision"] == n, "History mismatch")
                    t.update(
                        {k: last[k] for k in ("breakdown", "search", "link_release", "coverage") if k in last}
                    )
                    stats = t["runtime"].get("inference", {})
                    calls += (
                        len(stats.get("chat_stages", []))
                        + stats.get("embeddings", 0)
                        + stats.get("failed", 0)
                        + len(stats.get("rejected_stages", []))
                    )
                    turns.append(t)
            finally:
                api(client, "DELETE", "/sessions/current", token)
            append(dict(key=task["key"], request_sha256=fingerprint(task), turns=turns, ended=now()))
            print(i, task["key"], [t["status"] for t in turns], flush=True)
        check(code == source_hashes() and health == api(client, "GET", "/health"), "Runtime drift")
        append(dict(kind="end", sessions=len(tasks), finished=now(), calls=calls))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--lock")
    parser.add_argument("--input", type=Path, help="Pre-exported batches without labels")
    args = parser.parse_args()
    tasks = load(args.input) if args.input else {"focus": messages()}
    for name, group in tasks.items():
        check(name.isascii() and name.isalnum() and 0 < len(group) <= 120, "Bad batch")
        check(len(group) == len({t["key"] for t in group}), "Duplicate questions")
        check(all(set(t) == {"key", "messages"} for t in group), "Messages only")
    digest = lock(source_hashes(), tasks)
    print(digest, flush=True)
    if not args.live:
        return
    check(args.lock == digest, "Confirm runtime and messages")
    os.umask(0o077)
    folder = WORK / ("session-" + digest[:12])
    folder.mkdir(parents=True, exist_ok=False)
    with development_client() as (client, index):
        for name, group in tasks.items():
            check(lock(source_hashes(), tasks) == digest, "Agent changed")
            collect(client, index, folder / (name + ".jsonl"), group)


if __name__ == "__main__":
    main()
