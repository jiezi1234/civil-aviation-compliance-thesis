"""Bounded checks of the first missing-fact decision against the real development API."""
import argparse
import os
from pathlib import Path

from qa_eval.link_regression import check_health, development_client
from qa_eval.paired_protocol import REPORT as PREVIOUS
from qa_eval.paired_run import calls
from qa_eval.protocol import ARCHIVE, ROOT, check, fingerprint, load, now, pack
from qa_eval.run import api, observe, session
from qa_eval.scope_regression import source_hashes

REPORT=ARCHIVE.parent/"16-业务条件缺失识别与主动追问"
WORK=ROOT/".dev/qa-facts-16"
TRANSFER="e989fa920da9f2f0c1e2aa042d779a88807ce39926482d4a52aa4ec921a4d8ca"
LIMITS={"regression":150, "complete":130, "transfer":180, "legacy":120, "controls":125}


def subjects():
    previous=load(PREVIOUS/"cases.json")
    original=load(ARCHIVE/"cases.json")
    check(fingerprint(previous)==load(PREVIOUS/"freeze.json")["cases"],"Second study changed")
    check(fingerprint(original)==load(ARCHIVE/"freeze.json")["cases_sha256"],"First study changed")
    file=REPORT/"transfer.json"
    spec=load(file if file.is_file() else Path(__file__).with_name("transfer.json"))
    check(fingerprint(spec)==TRANSFER,"Transfer cases changed")
    return previous,original,spec["task"]


def tasks(part):
    previous,first,other=subjects()
    if part=="regression":
        data={r["id"]:[r["question"],r["reply"]] for r in previous if r["id"].startswith("C")}
    elif part=="complete":
        data={"F"+r["id"][1:]:[r["reply"]+" "+r["question"]] for r in previous if r["id"].startswith("C")}
    elif part=="legacy":
        data={"L"+r["id"][1:]:[r["question"]] for r in first if r["id"].startswith("C")}
    elif part=="controls":
        data={"S"+r["id"][1:]:[r["standalone"]] for r in previous if r["id"].startswith("C")}
        data.update({r["id"]:[r["question"]] for r in previous if r["id"] in
                     {"N30","N42","U01","U11","G04","D01","D08","A05","P03"}})
    elif part=="transfer":
        data={letter+r["id"][1:]:[r[field]] for r in other for letter,field in
              (("T","question"),("K","complete"),("O","overview"))}
    else:
        raise ValueError("Unknown block")
    return [dict(key=k,messages=data[k]) for k in sorted(data,key=lambda x:fingerprint(["conditions",x]))]


def lock(part):
    return dict(block=part, questions=fingerprint(tasks(part)), runtime=fingerprint(source_hashes()),
                limit=LIMITS[part],driver=fingerprint(Path(__file__).read_text("utf8")))


def conduct(client,index,folder,part,plan):
    check(lock(part)==plan,"Driver or service changed")
    todo=tasks(part)
    out=folder/(part+".jsonl")
    check(not out.exists(),"Use a new directory. Existing runs are immutable.")
    health=api(client,"GET","/health")
    check_health(health,False)
    observed={}
    used=0
    with out.open("x",encoding="utf8",newline="\n") as stream, observe(index,observed):
        def save(obj):
            stream.write(pack(obj)+"\n")
            stream.flush()
            os.fsync(stream.fileno())
        save(dict(kind="start",plan=plan,started=now(),health=health,code=source_hashes()))
        for task in todo:
            check(used+9*len(task["messages"])<=plan["limit"],"Call budget exhausted")
            turns=session(client,task,observed)
            used+=sum(calls(t) for t in turns)
            save(dict(key=task["key"],request=fingerprint(task),turns=turns,ended=now()))
        check(lock(part)==plan and api(client,"GET","/health")==health,"Runtime changed")
        save(dict(kind="end",finished=now(),sessions=len(todo),calls=used))
    print(part,len(todo),used,"stages",flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parts",nargs="+",choices=LIMITS)
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--lock")
    parser.add_argument("--folder")
    args=parser.parse_args()
    check(len(set(args.parts))==len(args.parts),"Repeated block")
    plans=[lock(p) for p in args.parts]
    digest=fingerprint(plans)
    print(digest,flush=True)
    if not args.live:
        return
    check(args.lock==digest and args.folder and Path(args.folder).name==args.folder
          and args.folder not in {".",".."},"Check lock and output name")
    os.umask(0o077)
    folder=WORK/args.folder
    folder.mkdir(parents=True,exist_ok=False)
    with development_client() as (client,index):
        for part,plan in zip(args.parts,plans,strict=True):
            conduct(client,index,folder,part,plan)


if __name__=="__main__":
    main()
