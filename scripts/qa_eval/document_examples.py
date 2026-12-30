"""Recheck the six former scenarios with a version and capture token-free UI histories."""

import argparse
import os
from pathlib import Path

from qa_eval.link_regression import api, check_health, development_client
from qa_eval.protocol import ROOT, check, fingerprint, load, now, save_new
from qa_eval.scope_regression import source_hashes

RUNTIME = "80833ad41e47fb3c9d874807108687d8ce20d4f6eee7e922d8a63567c1a684a5"


def tasks():
    from qa_eval import condition_recheck, document_run, document_transfer

    earlier = {t["key"]: t["messages"] for group in condition_recheck.batches().values() for t in group}
    current = {
        t["key"]: t["messages"] for t in document_run.questions() + document_transfer.batches(False)["probe"]
    }
    needed = {
        k: [*earlier[k], "2010年版" if k.endswith("04") else "CCAR-45-R4"]
        for k in ("B04", "E04", "V04", "B06", "E06", "V06")
    }
    for name in ("V09", "T11", "T10", "P20"):
        needed["demo-" + name] = current[name]
    needed["click"] = [current["B06"][0], 1, 1]
    needed["combined"] = [current["B04"][0], "2010年版，问的是组织办理颁发的具体事宜。"]
    return needed


def lock(batch):
    return fingerprint([RUNTIME, batch, Path(__file__).read_text("utf8")])


def capture(client, turns):
    token = api(client, "POST", "/sessions")["token"]
    records = []
    try:
        for i, message in enumerate(turns):
            action = "auto"
            if isinstance(message, int):
                message = records[-1]["context"]["clarification"]["options"][message]
                action = "followup"
            response = api(
                client, "POST", "/sessions/turns", token, dict(message=message, revision=i, action=action)
            )
            snapshot = response["session"]
            check(snapshot == api(client, "GET", "/sessions/current", token), "History mismatch")
            entry = snapshot["history"][-1]
            check(entry["answer"] == response["reply"]["answer"], "Wrong response")
            entry.get("agent", {}).pop("request_id", None)
            sources = {
                c["ref"]: api(client, "GET", f"/sessions/turns/{i + 1}/sources/{c['ref']}", token)
                for c in entry["citations"]
            }
            records.append(dict(entry=entry, context=snapshot["context"], sources=sources))
    finally:
        api(client, "DELETE", "/sessions/current", token)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--lock")
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    batch = load(args.input) if args.input else tasks()
    digest = lock(batch)
    check(fingerprint(source_hashes()) == RUNTIME, "Use the frozen source files")
    print(digest, flush=True)
    if not args.live:
        return
    check(
        args.lock == digest and len(batch) == 12 and sum(map(len, batch.values())) < 33,
        "Unexpected test scope",
    )
    os.umask(0o077)
    output = ROOT / ".dev/qa-docs-17" / ("examples-" + digest[:12] + ".json")
    check(not output.exists(), "Example batch exists")
    with development_client() as (client, _):
        health = api(client, "GET", "/health")
        check_health(health, False)
        runs = {}
        start = now()
        for key, turns in batch.items():
            runs[key] = capture(client, turns)
            print(key, [v["entry"]["status"] for v in runs[key]], flush=True)
        check(fingerprint(source_hashes()) == RUNTIME, "Runtime changed")
        save_new(
            output,
            dict(runtime=RUNTIME, lock=digest, started=start, finished=now(), health=health, runs=runs),
        )


if __name__ == "__main__":
    main()
