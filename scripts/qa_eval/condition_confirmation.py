"""One post-freeze probe of both versions. No labels or source IDs in test requests."""

import argparse
import os
from pathlib import Path

from qa_eval.link_regression import conduct, development_client
from qa_eval.protocol import ARCHIVE, ROOT, check, fingerprint, load
from qa_eval.scope_regression import source_hashes

REPORT = ARCHIVE.parent / "16-业务条件缺失识别与主动追问"
DIGEST = "037bb5f857eaae3eee60418a875419c43e0db3b60fb6fe4ec2f44406f84c7b64"


def fixed():
    f = REPORT / "confirmation.json"
    spec = load(f if f.is_file() else Path(__file__).with_name("confirmation.json"))
    check(fingerprint(spec) == DIGEST, "Fixed program or inputs changed")
    return spec


def questions():
    items = {}
    for row in fixed()["task"]:
        i = row["id"][1:]
        items["B" + i] = [row["question"], row["statement"]]
        items["E" + i] = [row["complete"]]
        items["V" + i] = [row["overview"]]
    check(len(items) == 24 and sum(map(len, items.values())) == 32, "New session count")
    return [dict(key=k, messages=items[k]) for k in sorted(items, key=lambda k: fingerprint(["probe", k]))]


def lock(code):
    check(fingerprint(code) in (fixed()["previous"], fixed()["runtime"]), "Not a frozen version")
    return fingerprint([DIGEST, questions(), code, Path(__file__).read_text("utf8")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--lock")
    args = parser.parse_args()
    code = source_hashes()
    digest = lock(code)
    print(digest, flush=True)
    if not args.live:
        return
    check(args.lock == digest, "Confirm the printed lock for this version")
    os.umask(0o077)
    arm = "before" if fingerprint(code) == fixed()["previous"] else "live"
    dest = ROOT / ".dev/qa-facts-16" / (arm + "-confirmation")
    dest.mkdir(parents=True, exist_ok=False)
    with development_client() as (client, index):
        check(lock(source_hashes()) == digest, "Code changed before startup")
        conduct(client, index, dest / "confirmation.jsonl", questions(), False)


if __name__ == "__main__":
    main()
