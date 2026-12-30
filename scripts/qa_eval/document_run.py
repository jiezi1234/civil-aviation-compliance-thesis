"""Run isolated, document-address regression conversations. Send only the user's words."""

import argparse
import os
from pathlib import Path

from qa_eval.link_regression import conduct, development_client
from qa_eval.protocol import ARCHIVE, ROOT, check, fingerprint, load
from qa_eval.scope_regression import source_hashes

REPORT = ARCHIVE.parent / "17-文件与版本定位"
SPEC = "61df1be8d586270ced65b35fa2ab697885d844fe90e9e7da0bab6f18832d31ca"


def fixed():
    spec = load(REPORT / "cases.json")
    check(fingerprint(spec) == SPEC, "Document test set changed")
    return spec


def questions():
    return [dict(key=r["key"], messages=r["messages"]) for r in fixed()["cases"]]


def lock(code, tasks):
    return fingerprint([SPEC, code, tasks, Path(__file__).read_text("utf8")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--lock")
    parser.add_argument("--input", type=Path, help="Pre-exported messages on the test server")
    args = parser.parse_args()
    tasks = load(args.input) if args.input else questions()
    check(len(tasks) == len({r["key"] for r in tasks}) == 59, "Session count")
    check(all(set(r) == {"key", "messages"} for r in tasks), "Messages only")
    digest = lock(source_hashes(), tasks)
    print(digest, flush=True)
    if not args.live:
        return
    check(args.lock == digest, "Verify the run lock before using live inference")
    os.umask(0o077)
    folder = ROOT / ".dev/qa-docs-17" / ("session-" + digest[:12])
    folder.mkdir(parents=True, exist_ok=False)
    with development_client() as (client, index):
        check(lock(source_hashes(), tasks) == digest, "Agent changed")
        conduct(client, index, folder / "sessions.jsonl", tasks, False)


if __name__ == "__main__":
    main()
