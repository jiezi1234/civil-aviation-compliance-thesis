"""Offline fragment-aware extraction. Preview requests or replay saved replies. Never releases graph facts."""
import argparse
import json
from pathlib import Path
import sys

import caac_clause_inputs as inputs
import caac_clause_coverage as coverage
import caac_whole_pipeline as old
import caac_whole_metrics as metrics
from caac_whole_tasks import sg, ctx, reserve, SCALE, ensure

STAGES=("primary","dual","final")


def preview(c,sid):
    t=inputs.target(c)
    jobs=[inputs.job(c,sid,k) for k in ("whole","blind")]
    return dict(tree=inputs.tree.build(t),requests=jobs,estimate=sum(map(reserve,jobs))/SCALE,
                issued=0,authority="source_only",dispatched=False)


def infer(c,sid,whole,blind=None,local=None):
    """Everything here uses only T, the context supplied by the source gate, and fresh readings."""
    data=inputs.prepare(c,sid,whole,blind,local)
    channels=list(data["readings"])
    stages={}
    for name,n in zip(STAGES,range(1,len(channels)+1)):
        case,report=coverage.process(c["T"],sid,data,channels[:n])
        stages[name]=metrics.projection(case)
    if "dual" in stages and "final" not in stages and not data["recheck"]:
        stages["final"]=stages["dual"]
    outstanding=None
    if data["recheck"] and blind is not None and local is None:
        outstanding=inputs.job(c,sid,"local",[r["i"] for r in data["recheck"]])
    return dict(sample_id=sid,packet_sha256=sg.digest(sg.pack(c)),case=case,coverage=report,
                stages=stages,local_request=outstanding,issued=0,authority="draft_only",**data)


def verify(c,sid,whole,blind,local,result):
    ensure(result.get("authority")=="draft_only" and result.get("issued")==0,"Output must be a draft")
    expected=infer(c,sid,whole,blind,local)
    ensure(sg.pack(expected)==sg.pack(result),"Source or extraction replay mismatch")
    return len(result["case"]["cards"])


def load_response(path,k,sid):
    if path is None:
        return None
    text=path.read_text("utf-8-sig")
    # Keep malformed and duplicate-key replies intact for the audit. Never trust a loose response ID.
    try:
        obj=json.loads(text,object_pairs_hook=inputs.schema.inspect.unique,parse_constant=inputs.schema.inspect.forbid)
    except (ValueError,RecursionError):
        return text
    if isinstance(obj,dict) and "replies" in obj:
        key=("inspect" if k=="local" else k)
        ident=("check-" if k=="local" else "v2-")+sid
        reply=obj["replies"].get(key,{}).get(ident)
        if k=="local" and reply is None:
            return None
        ensure(isinstance(reply,dict) and "id" in reply,"Missing registered response")
        return reply
    return obj if isinstance(obj,dict) and "text" in obj else text


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    source=ap.add_mutually_exclusive_group(required=True)
    source.add_argument("--unit",help="Unit identifier in the frozen source database")
    source.add_argument("--packet",type=Path,help="One packet or a mapping of sample IDs to packets")
    ap.add_argument("--sid",required=True)
    for k in ("whole","blind","local"):
        ap.add_argument("--"+k,type=Path,help="Raw JSON answer or registered snapshot")
    ap.add_argument("--output",type=Path,help="Create once or confirm byte-equivalent JSON")
    args=ap.parse_args()
    if args.unit:
        c=old.packet(args.unit)
    else:
        content=ctx.read(args.packet)
        c=content if "T" in content else content[args.sid]
    if args.whole is None:
        ensure(not args.blind and not args.local,"Missing primary reply")
        result=preview(c,args.sid)
    else:
        replies=[load_response(getattr(args,k),k,args.sid) for k in ("whole","blind","local")]
        result=infer(c,args.sid,*replies)
        verify(c,args.sid,*replies,result)
    if args.output:
        ctx.freeze(args.output,result)
        print("sha256",sg.file_sha(args.output),"issued",result["issued"])
    else:
        sys.stdout.write(sg.pack(result)+"\n")


if __name__=="__main__":
    main()
