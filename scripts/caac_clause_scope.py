"""Commit the exact local questions before asking them. No labels or model credentials required."""
import argparse
from pathlib import Path
import caac_clause_run as run
import caac_clause_inputs as inputs
from caac_whole_tasks import ctx, sg


def scope(tag):
    p=run.raw_path(tag+"读")
    replies=ctx.read(p)["replies"]
    targets={}
    reasons={}
    for sid,c in sorted(run.packets(tag).items()):
        data=inputs.prepare(c,sid,*inputs.raw_pair(replies,sid))
        if data["recheck"]:
            reasons[sid]=data["recheck"]
            targets[sid]=[q["i"] for q in data["recheck"]]
    scripts=[Path(__file__),*(Path(m.__file__) for m in (inputs,inputs.reading,inputs.audit,inputs.tree,inputs.schema))]
    return dict(inputs=sg.file_sha(p),targets=targets,reasons=reasons,
                selected_by={p.name:sg.file_sha(p) for p in scripts},authority="draft_only",issued=0)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("tag",choices=["G","H"])
    ap.add_argument("--register",action="store_true")
    args=ap.parse_args()
    value=scope(args.tag)
    if args.register:
        ctx.freeze(run.scope_path(args.tag),value)
    print("cases",len(value["targets"]),"fragments",sum(len(v) for v in value["targets"].values()),
          "digest",sg.digest(sg.pack(value)))


if __name__=="__main__":
    main()
