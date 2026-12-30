"""Post-primary paired recovery experiment. A thrown exception is not an observed outage."""
import argparse
import os
from pathlib import Path
from unittest.mock import patch

from .judge import inspect_turn
from .link_regression import check_health, development_client
from .paired_data import parse
from .paired_protocol import COMMITS, REPORT
from .paired_run import calls, snapshot
from .protocol import check, fingerprint, load, now, pack, sha
from .run import api, observe, record_turn
from .scope_regression import source_hashes

TARGETS = {"N01":"select","G01":"graph","N02":"select","G03":"graph"}
RETRY = "重试本题"


def plan(freeze,parts):
    messages = {t["key"]:t["messages"][0] for p,ts in parts.items() if p.startswith("main")
                for t in ts if t["key"] in TARGETS}
    return dict(primary=fingerprint(freeze),protocol=sha(Path(__file__).read_text("utf8")),
                cases=[dict(key=k,stage=stage,message=messages[k]) for k,stage in TARGETS.items()],
                retry=RETRY,order=list(COMMITS),budget=60)


def exercise(arm, work, spec, code):
    from qa_dev.provider import Models
    from qa_dev.cross_store import GraphReader, Offline
    completed = Models._complete
    opening = GraphReader.open
    active = None
    injections = []
    def trigger():
        injections.append(active)
    def fail_at_choice(model,client,*args):
        # The older SDK wrapper passed only args. Its pending request already has the stage label.
        stage = args[0] if arm=="after" else model.calls[-1]["stage"]
        if active=="select" and stage==active:
            trigger()
            raise TimeoutError()
        return completed(model,client,*args)
    def fail_graph(reader,*args,**kwargs):
        if active=="graph":
            trigger()
            raise Offline()
        return opening(reader,*args,**kwargs)

    observed={}
    path=work/("drill-"+arm+".jsonl")
    with development_client() as (client,index), observe(index,observed), \
            patch.object(Models,"_complete",fail_at_choice), patch.object(GraphReader,"open",fail_graph), \
            path.open("x",encoding="utf8",newline="\n") as stream:
        def write(obj):
            stream.write(pack(obj)+"\n")
            stream.flush()
            os.fsync(stream.fileno())
        health=api(client,"GET","/health")
        check_health(health,arm=="before")
        check(fingerprint(source_hashes())==code,"Wrong arm")
        write(dict(kind="start",arm=arm,lock=fingerprint(spec),started=now(),runtime=code,health=health))
        count=0
        for test in spec["cases"]:
            check(count+18 <= spec["budget"], "Drill budget exhausted")
            token=api(client,"POST","/sessions")["token"]
            injections.clear()
            events=[]
            context=[]
            try:
                for n,message in enumerate((test["message"],RETRY),1):
                    active=test["stage"] if n==1 else None
                    t=record_turn(client,token,n,message,observed)
                    session=api(client,"GET","/sessions/current",token)
                    state=session["context"]
                    retry=state.get("retry_turn") or {}
                    context.append(dict(saved_retry=bool(retry or state.get("retry_query")),
                                        revision=session["revision"],root_matches=state.get("root")==test["message"],
                                        candidate_only=bool(session["history"][-1].get("candidate_only"))))
                    count+=calls(t)
                    events.append(t)
                check(events[0]["answer"]==session["history"][0]["answer"],"First reply was overwritten")
            finally:
                active=None
                api(client,"DELETE","/sessions/current",token)
            write(dict(key=test["key"],triggered=list(injections),events=events,context=context,finished=now()))
            print(arm,test["key"],len(injections),[t["status"] for t in events],flush=True)
        write(dict(kind="end",finished=now(),attempts=count))


def verify(parts,freeze,rows,cases):
    from datetime import datetime
    spec=load(REPORT/"drill.json")
    check(spec==dict(plan(freeze,parts),frozen=spec["frozen"]),"Drill plan changed")
    out={}
    moment=datetime.fromisoformat(spec["frozen"])
    for a in spec["order"]:
        log=parse((REPORT/("drill-"+a+".jsonl")).read_text("utf8"))
        head,end=log[0],log[-1]
        check(head["kind"]=="start" and head["arm"]==a and head["lock"]==fingerprint(spec)
              and head["runtime"]==freeze["runtime"][a] and end["kind"]=="end", "Unbound exercise")
        check_health(head["health"],a=="before")
        check(moment<=datetime.fromisoformat(head["started"]), "Drill sequence")
        moment=datetime.fromisoformat(head["started"])
        results={}
        attempts=0
        for planrow,row in zip(spec["cases"],log[1:-1],strict=True):
            key=planrow["key"]
            check(key==row["key"] and set(row["triggered"])=={planrow["stage"]}, "Fault was not injected")
            initial,retry=row["events"]
            check(moment<=datetime.fromisoformat(row["finished"]),"Drill row order")
            moment=datetime.fromisoformat(row["finished"])
            attempts+=calls(initial)+calls(retry)
            check(initial["history_ok"] and retry["history_ok"] and
                  [s["revision"] for s in row["context"]]==[1,2],"History not preserved")
            audit=inspect_turn(cases[key],key,1,retry,rows)
            results[key]=dict(fault=planrow["stage"],injected=len(row["triggered"]),
                              error=initial["decision"]["action"]=="error",
                              reason=initial["decision"]["reason"],
                              saved=row["context"][0]["saved_retry"],
                              retry_action=retry["action"],retry_reason=retry["decision"]["reason"],
                              recovered=audit["automation"])
        check(attempts==end["attempts"]<=spec["budget"] and moment<=datetime.fromisoformat(end["finished"]),
              "Drill accounting")
        moment=datetime.fromisoformat(end["finished"])
        out[a]=results
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare",action="store_true")
    parser.add_argument("--work",type=Path)
    parser.add_argument("--live",choices=COMMITS)
    parser.add_argument("--lock")
    arg=parser.parse_args()
    if arg.prepare:
        from .paired_protocol import locked
        from .protocol import save_new
        data,parts=locked()
        spec=dict(plan(data["freeze"],parts),frozen=now())
        save_new(REPORT/"drill.json",spec)
        print(fingerprint(spec))
        return
    os.umask(0o077)
    check(arg.live and arg.work and arg.lock, "Explicit arm, working directory and lock required")
    directory=arg.work.resolve()
    freeze=load(directory/"freeze.json")
    spec=load(directory/"drill.json")
    check(spec==dict(plan(freeze,load(directory/"blind.json")),frozen=spec["frozen"])
          and fingerprint(spec)==arg.lock,"Drill drift")
    check(all((directory/(a+"-stress.jsonl")).exists() and
              parse((directory/(a+"-stress.jsonl")).read_text("utf8"))[-1]["kind"]=="end"
              for a in COMMITS),"Wait for primary blocks")
    if arg.live=="after":
        check(parse((directory/"drill-before.jsonl").read_text("utf8"))[-1]["kind"]=="end",
              "Before arm missing")
    with snapshot(arg.live,directory):
        exercise(arg.live,directory,spec,freeze["runtime"][arg.live])


if __name__=="__main__":
    main()
