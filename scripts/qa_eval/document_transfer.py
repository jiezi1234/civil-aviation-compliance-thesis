"""Post-freeze transfer test and optional replay of the preceding business-condition suite."""

import argparse
import os
from pathlib import Path

from qa_eval.link_regression import conduct, development_client
from qa_eval.protocol import ARCHIVE, ROOT, check, fingerprint, load
from qa_eval.scope_regression import source_hashes

REPORT = ARCHIVE.parent / "17-文件与版本定位"
SPEC = "0e62f21776d6817e65ac258a6db86fe8b5e1285117e87f17c4caf6a33bbd4a3b"


def fixed():
    spec = load(REPORT / "transfer.json")
    check(fingerprint(spec) == SPEC, "Changed transfer questions")
    return spec


def batches(recheck):
    tasks = {"probe": [dict(key=t["key"], messages=t["messages"]) for t in fixed()["cases"]]}
    if recheck:
        from qa_eval.condition_recheck import batches as previous_tasks

        tasks.update(previous_tasks())
    return tasks


def lock(code, tasks):
    return fingerprint([SPEC, code, tasks, Path(__file__).read_text("utf8")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--lock")
    parser.add_argument("--input", type=Path, help="Pre-exported messages on the test server")
    parser.add_argument("--recheck", action="store_true")
    args = parser.parse_args()
    tasks = load(args.input) if args.input else batches(args.recheck)
    check(len(tasks["probe"]) == 24 and len(tasks) in (1, 3), "Scope")
    check(all(set(t) == {"key", "messages"} for group in tasks.values() for t in group), "Messages only")
    digest = lock(source_hashes(), tasks)
    print(digest, flush=True)
    if not args.live:
        return
    check(args.lock == digest, "Confirm the runtime and messages")
    os.umask(0o077)
    folder = ROOT / ".dev/qa-docs-17" / ("transfer-" + digest[:12])
    folder.mkdir(parents=True, exist_ok=False)
    with development_client() as (client, index):
        for name in ("probe", "conversations", "singles"):
            if name in tasks:
                check(lock(source_hashes(), tasks) == digest, "Changed source code")
                conduct(client, index, folder / (name + ".jsonl"), tasks[name], False)


if __name__ == "__main__":
    main()
