"""Metered, blind paired run. Use one worker at a time. Never replace completed answers."""
import argparse
from contextlib import contextmanager
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from .link_regression import check_health, development_client
from .paired_protocol import COMMITS, BUDGET, SUPPORT, check_lock, order
from .protocol import ROOT, check, fingerprint, load, now, pack, sha
from .run import api, observe, record_turn
from .scope_regression import source_hashes


def instrument_hashes():
    folder = Path(__file__).parent
    import qa_eval
    def digest(name):
        p = folder / name
        if not p.is_file():
            p = Path(qa_eval.__file__).parent / name
        return sha(p.read_text("utf8"))
    return {name:digest(name) for name in SUPPORT}


@contextmanager
def snapshot(arm, work):
    """Import the entire service from a git object. Keep instrumentation out of both trees."""
    code = COMMITS[arm]
    check("qa_dev" not in sys.modules, "One process per block is required")
    with TemporaryDirectory(dir=work) as base:
        folder = Path(base)
        tar = subprocess.check_output(["git", "archive", "--format=tar", code, "--", "scripts"], cwd=ROOT)
        with tarfile.open(fileobj=io.BytesIO(tar)) as tree:
            tree.extractall(folder, members=[m for m in tree if not m.name.startswith("scripts/qa_eval")],
                            filter="data")
        for name in ("data","docs"):
            (folder/name).symlink_to(ROOT/name, target_is_directory=True)
        sys.path.insert(0,str(folder/"scripts"))
        try:
            import qa_dev
            check(Path(qa_dev.__file__).is_relative_to(folder), "Wrong service package")
            yield folder
        finally:
            sys.path.pop(0)


def calls(turn):
    inf = turn["runtime"].get("inference", {})
    return (len(inf.get("chat_stages", []))+inf.get("embeddings",0)+inf.get("failed",0)
            +len(inf.get("rejected_stages", [])))


def batch(client,index,work,arm,part,tasks,lock,health,spent):
    """Only message and revision go to a fresh private session. Record all stages and citations."""
    observed = {}
    code = source_hashes()
    file = work/(arm+"-"+part+".jsonl")
    with file.open("x",encoding="utf8",newline="\n") as stream, observe(index,observed):
        def append(obj):
            stream.write(pack(obj)+"\n")
            stream.flush()
            os.fsync(stream.fileno())
        append(dict(kind="start",started=now(),arm=arm,part=part,code=code,health=health,
                    lock=fingerprint(lock),commit=COMMITS[arm],requests=fingerprint(tasks)))
        used = 0
        for task in tasks:
            check(spent+used+9*len(task["messages"]) <= BUDGET, "Call budget exhausted")
            token = api(client,"POST","/sessions")["token"]
            turns = []
            try:
                for n,message in enumerate(task["messages"],1):
                    turn = record_turn(client,token,n,message,observed)
                    last = api(client,"GET","/sessions/current",token)["history"][-1]
                    turn.update({k:last[k] for k in ("search","link_release","coverage","candidate_only",
                                                      "interrupted_ms") if k in last})
                    check(turn["answer"] == last["answer"], "History changed after observation")
                    used += calls(turn)
                    turns.append(turn)
            finally:
                api(client,"DELETE","/sessions/current",token)
            append(dict(key=task["key"],request_sha256=fingerprint(task),turns=turns,ended=now()))
            print(arm,part,task["key"],used,flush=True)
        check(health==api(client,"GET","/health") and source_hashes()==code, "Runtime drift")
        append(dict(kind="end",finished=now(),sessions=len(tasks),calls=used))


def completed(work,stop,lock):
    import json
    spent = {k:0 for k in COMMITS}
    for arm,part in order():
        if (arm,part)==stop:
            return spent[arm]
        path = work/(arm+"-"+part+".jsonl")
        log = [json.loads(line) for line in path.read_bytes().splitlines()]
        check(log[0]["lock"]==fingerprint(lock) and log[-1]["kind"]=="end" and
              log[-1]["sessions"]==len(log)-2,"Unfinished or different earlier block")
        spent[arm] += log[-1]["calls"]
    raise ValueError("Unknown block")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work",type=Path,required=True)
    parser.add_argument("--probe",choices=COMMITS)
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--lock")
    parser.add_argument("--block",type=int,choices=range(len(order())))
    args = parser.parse_args()
    os.umask(0o077)
    work = args.work.resolve()
    work.mkdir(parents=True,exist_ok=True)
    if args.probe:
        check(not args.live, "A probe is offline")
        arm = args.probe
    else:
        check(args.live and args.block is not None, "Explicit metered block required")
        arm,part = order()[args.block]
        lock,parts = load(work/"freeze.json"),load(work/"blind.json")
        check_lock(lock,parts)
        check(args.lock==fingerprint(lock) and lock["scripts"]==instrument_hashes(),"Unapproved change")
        spent = completed(work,(arm,part),lock)
        check(not (work/(arm+"-"+part+".jsonl")).exists(),"Refusing a second draw")
    with snapshot(arm,work), development_client() as (client,index):
        health = api(client,"GET","/health")
        check_health(health,arm=="before")
        digest = fingerprint(source_hashes())
        print(arm,health["chat_model"],health["cross"]["edges"],digest,flush=True)
        if args.live:
            check(digest==lock["runtime"][arm],"Arm changed")
            batch(client,index,work,arm,part,parts[part],lock,health,spent)


if __name__=="__main__":
    main()
