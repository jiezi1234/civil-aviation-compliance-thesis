"""Locked final sample. Reuse the live-session transport and audit of link_regression."""

import argparse
import os
from pathlib import Path

from qa_eval.link_regression import conduct, development_client
from qa_eval.protocol import ARCHIVE, ROOT, check, fingerprint, load
from qa_eval.scope_regression import source_hashes

REPORT = ARCHIVE.parent / "16-业务条件缺失识别与主动追问"
DIGEST = "64eca0416b4c68987c6e9abc3b48419f0061a5cd2d178739f1ab46b92dc9a654"


def questions():
    f = REPORT / "holdout.json"
    spec = load(f if f.is_file() else Path(__file__).with_name("holdout.json"))
    check(fingerprint(spec) == DIGEST, "Final sample changed")
    messages = {}
    for item in spec["task"]:
        i = item["id"][1:]
        messages["W" + i] = [item["question"], item["statement"]]
        messages["Y" + i] = [item["complete"]]
        messages["Z" + i] = [item["overview"]]
    check(len(messages) == 24 and sum(map(len, messages.values())) == 32, "Final session count changed")
    return [
        dict(key=k, messages=messages[k]) for k in sorted(messages, key=lambda k: fingerprint(["final", k]))
    ]


def lock():
    return fingerprint([DIGEST, questions(), source_hashes(), Path(__file__).read_text("utf8")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--lock")
    parser.add_argument("--folder")
    args = parser.parse_args()
    print(lock(), flush=True)
    if not args.live:
        return
    check(
        args.lock == lock()
        and args.folder
        and args.folder.isascii()
        and args.folder.replace("-", "").isalnum(),
        "Verify final code hash and folder",
    )
    os.umask(0o077)
    dest = ROOT / ".dev/qa-facts-16" / args.folder
    dest.mkdir(parents=True, exist_ok=False)
    with development_client() as (client, index):
        check(lock() == args.lock, "Service drift")
        conduct(client, index, dest / "holdout.jsonl", questions(), False)


if __name__ == "__main__":
    main()
