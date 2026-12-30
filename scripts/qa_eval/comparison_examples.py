"""Token-free comparison examples for the browser regression and evidence links."""

import argparse
import os
from pathlib import Path

from qa_eval.comparison_run import WORK, messages
from qa_eval.document_examples import capture
from qa_eval.link_regression import api, check_health, development_client
from qa_eval.protocol import check, fingerprint, load, now, save_new
from qa_eval.scope_regression import source_hashes


def tasks():
    by_key = {item["key"]: item["messages"] for item in messages()}
    by_topic = {item["key"]: item["messages"] for item in messages("free")}
    return {
        "document": [by_topic["F10"][0], 0],
        "edition": [by_topic["F11"][0], 1],
        "order": by_key["A16"],
        "gap": by_key["M03"],
        "version": [by_key["V06"][0], 1],
        "conditional": by_key["O06"],
        "third": by_key["V03"],
        "joint": by_key["O02"],
        "partial": by_key["M09"],
        "individual": [by_key["C01"][0], 0],
    }


def lock(code, batch):
    return fingerprint([code, batch, Path(__file__).read_text("utf8")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--lock")
    args = parser.parse_args()
    batch = load(args.input) if args.input else tasks()
    digest = lock(source_hashes(), batch)
    print(digest, flush=True)
    if not args.live:
        return
    check(args.lock == digest and len(batch) == 10 and sum(map(len, batch.values())) <= 16, "Batch drift")
    os.umask(0o077)
    output = WORK / ("screens-" + digest[:12] + ".json")
    check(not output.exists(), "Examples already exist")
    start = now()
    with development_client() as (client, _):
        health = api(client, "GET", "/health")
        check_health(health, False)
        runs = {}
        for key, turns in batch.items():
            runs[key] = capture(client, turns)
            print(key, [v["entry"]["status"] for v in runs[key]], flush=True)
        check(lock(source_hashes(), batch) == digest, "Runtime changed")
        save_new(output, dict(lock=digest, started=start, finished=now(), health=health, runs=runs))


if __name__ == "__main__":
    main()
