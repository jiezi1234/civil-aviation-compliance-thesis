"""One paired follow-up study, locked after the service and before any new answer."""

import argparse
import os
from pathlib import Path

from qa_eval.link_regression import check_health, development_client
from qa_eval.paired_run import calls
from qa_eval.protocol import ARCHIVE, ROOT, check, fingerprint, load, now, pack
from qa_eval.run import api, observe, session
from qa_eval.scope_regression import source_hashes

REPORT = ARCHIVE.parent / "16-业务条件缺失识别与主动追问"
FRESH = "e8df2000bc308b51ffded0efae1e32aab4fed78488c0c3e9875dc1e4347258f9"
PREVIOUS = "e989fa920da9f2f0c1e2aa042d779a88807ce39926482d4a52aa4ec921a4d8ca"
BUDGET = 230


def questions():
    def cases(filename, digest):
        path = REPORT / filename
        source = load(path if path.is_file() else Path(__file__).with_name(filename))
        check(fingerprint(source) == digest, "Question set changed")
        return source["task"]

    items = {}
    for row in cases("fresh.json", FRESH):
        suffix = row["id"][1:]
        items["H" + suffix] = [row["question"], row["statement"]]
        items["I" + suffix] = [row["complete"]]
        items["J" + suffix] = [row["overview"]]
    for row in cases("transfer.json", PREVIOUS):
        items["X" + row["id"][1:]] = [row["question"], row["statement"]]
    check(len(items) == 32 and sum(map(len, items.values())) == 48, "Follow-up schedule")
    return [
        dict(key=k, messages=items[k]) for k in sorted(items, key=lambda k: fingerprint(["challenge", k]))
    ]


def plan():
    return dict(
        block="challenge",
        questions=fingerprint(questions()),
        runtime=fingerprint(source_hashes()),
        limit=BUDGET,
        driver=fingerprint(Path(__file__).read_text("utf8")),
    )


def run(path, frozen):
    with development_client() as (client, index), path.open("x", encoding="utf8", newline="\n") as f:

        def emit(event):
            f.write(pack(event) + "\n")
            f.flush()
            os.fsync(f.fileno())

        health = api(client, "GET", "/health")
        check_health(health, False)
        check(plan() == frozen, "Changed trial")
        emit(dict(kind="start", plan=frozen, started=now(), health=health, code=source_hashes()))
        observed = {}
        used = 0
        tasks = questions()
        with observe(index, observed):
            for task in tasks:
                check(used + 9 * len(task["messages"]) <= BUDGET, "Call budget exhausted")
                turns = session(client, task, observed)
                used += sum(calls(t) for t in turns)
                emit(dict(key=task["key"], request=fingerprint(task), turns=turns, ended=now()))
        check(plan() == frozen and api(client, "GET", "/health") == health, "Service changed")
        emit(dict(kind="end", finished=now(), sessions=len(tasks), calls=used))
        print(len(tasks), used, "stages", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--folder")
    parser.add_argument("--lock")
    args = parser.parse_args()
    frozen = plan()
    print(fingerprint(frozen), flush=True)
    if not args.live:
        return
    check(
        args.lock == fingerprint(frozen)
        and args.folder
        and args.folder.isascii()
        and args.folder.replace("-", "").isalnum(),
        "Invalid lock or path",
    )
    os.umask(0o077)
    folder = ROOT / ".dev/qa-facts-16" / args.folder
    folder.mkdir(parents=True, exist_ok=False)
    run(folder / "challenge.jsonl", frozen)


if __name__ == "__main__":
    main()
