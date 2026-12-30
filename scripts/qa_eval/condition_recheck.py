"""Post-study regression only. The submitted file contains messages and test identifiers."""

import argparse
import os
from pathlib import Path

from qa_eval.link_regression import conduct, development_client
from qa_eval.protocol import ROOT, check, fingerprint, load
from qa_eval.scope_regression import source_hashes


def batches():
    from qa_eval import condition_challenge, condition_confirmation, condition_holdout, condition_run

    items = []
    for name in ("controls", "regression", "legacy", "complete", "transfer"):
        items.extend(t for t in condition_run.tasks(name) if not t["key"].startswith("T"))
    items.extend(condition_challenge.questions())  # X already contains every T prompt.
    items.extend(condition_holdout.questions())
    items.extend(condition_confirmation.questions())
    check(len(items) == len({i["key"] for i in items}) == 161, "Duplicate regression")
    return {
        "conversations": [i for i in items if len(i["messages"]) == 2],
        "singles": [i for i in items if len(i["messages"]) == 1],
    }


def lock(code, tasks):
    return fingerprint([code, tasks, Path(__file__).read_text("utf8")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--lock")
    parser.add_argument("--input", type=Path, help="Optional pre-exported messages on the test server")
    args = parser.parse_args()
    tasks = load(args.input) if args.input else batches()
    check(len(tasks["conversations"]) == 46 and len(tasks["singles"]) == 115, "Session count")
    digest = lock(source_hashes(), tasks)
    print(digest, flush=True)
    if not args.live:
        return
    check(args.lock == digest, "Verify the regression lock before running")
    os.umask(0o077)
    folder = ROOT / ".dev/qa-facts-16" / ("recheck-" + digest[:12])
    folder.mkdir(parents=True, exist_ok=False)
    with development_client() as (client, index):
        for name in ("conversations", "singles"):
            check(lock(source_hashes(), tasks) == digest, "Agent changed")
            conduct(client, index, folder / (name + ".jsonl"), tasks[name], False)


if __name__ == "__main__":
    main()
