"""Offline structural stress test and post-test accounting of review workload.
No new material, inference, semantic labels, score changes or graph writes.
"""
import argparse
from pathlib import Path
from collections import Counter

import caac_clause_audit as audit
import caac_clause_holdout as hold
import caac_clause_review as review
from caac_clause_study import file
from caac_whole_tasks import ctx,sg,ensure


def stress(rows):
    counts=Counter()
    kinds=Counter()
    warnings=Counter()
    by_size=Counter()
    digests=[]
    lengths=[]
    for key,articles in sorted(rows.items()):
        for unit in articles:
            t=unit["body_text"]
            z=audit.schema.tree.build(t)
            # Independent checks on lossless text, structural paths and list membership.
            pos=0
            nodes=z["nodes"]
            leaves=z["leaves"]
            for n,x in enumerate(leaves,1):
                i,j,s=x["span"]
                ensure(i==pos and i<j and n==x["i"] and t[i:j]==s,"Invalid fragment")
                pos=j
                item_ids=[]
                k=x["node"]
                while k:
                    node=nodes[k]
                    ensure(node["start"]<=i<j<=node["stop"],"Out of parent")
                    if node["kind"]=="item":
                        item_ids.append(k)
                    k=node["parent"]
                ensure(item_ids[::-1]==x["items"],"Wrong list path")
                for a,b,q in x["connectors"]:
                    ensure(i<=a<b<=j and t[a:b]==q,"Unbound connective")
            ensure(pos==len(t) and "".join(x["span"][2] for x in leaves)==t,"Text gap")
            shape=audit.geometry(t,z)
            attrs=audit.attributes(t,z,shape)
            ensure(sorted(attrs)==list(range(1,len(leaves)+1)),"Missing structural attributes")
            for g in shape["lists"]:
                for m in g["members"]:
                    ensure(m["ids"] and m["ids"]==[x["i"] for x in leaves if m["node"] in x["items"]],
                           "List membership drift")
            counts.update(articles=1,characters=len(t),pieces=len(leaves),lists=len(shape["lists"]),
                          with_list=bool(shape["lists"]),nested=any(len(x["items"])>=2 for x in leaves),
                          warning_articles=bool(z["issues"]),outside_request_limit=len(t)>6000 or len(leaves)>200)
            lengths.append((len(t),len(leaves)))
            by_size["under_30" if len(t)<30 else "over_330" if len(t)>330 else "30_to_330"]+=1
            warnings.update(i for i,_ in z["issues"])
            kinds.update(g["type"] for g in shape["lists"])
            digests.append([key,unit["unit_id"],sg.digest(sg.pack(z))])
    return dict(files=len(rows),counts=dict(counts),list_types=dict(kinds),issues=dict(warnings),
                length_bands=dict(by_size),longest=max(x[0] for x in lengths),
                largest_piece_count=max(x[1] for x in lengths),index_sha256=sg.digest(sg.pack(digests)))


def workload(tag,development=False):
    """Generate questions before joining any evaluation errors. Count fragments and positions separately."""
    examples=ctx.read(file(tag,"逐片候选"))["results"]
    revision=ctx.read(file(tag,"修正回放")) if development else None
    alerts={}
    records={}
    for sid,entry in sorted(examples.items()):
        d={**entry,**(revision["changes"].get(sid,{}) if revision else {})}
        alerts[sid]=review.probe(d)
        for z in d["coverage"]["forward"]:
            q=dict(sid=sid,i=z["i"],state=z["state"],span=z["span"],asked=bool(z["questions"]),
                   extra=[a["code"] for a in alerts[sid]["alerts"] if a["i"]==z["i"]],
                   misses=[],spurious=[])
            records[(sid,z["i"])]=q
    score=revision["deltas"] if development else ctx.read(file(tag,"配对评估"))["diffs"]["baseline"]
    errors=score["action"]
    for field,label in [("remaining_fn","misses"),("remaining_fp","spurious")]:
        for a in errors["items"][field]:
            left,right,word=a["span"]
            # Same convention as the reader: assign each error to the first character of its head.
            s=a["sid"]
            [row]=[q for (k,i),q in records.items() if k==s and q["span"][0]<=left<q["span"][1]]
            row[label].append(dict(span=a["span"],kind=a["kind"]))
    def count(items):
        rows=list(items)
        return dict(pieces=len(rows),with_error=sum(bool(q["misses"] or q["spurious"])for q in rows),
                    missing=sum(len(q["misses"])for q in rows),spurious=sum(len(q["spurious"])for q in rows))
    backlog={}
    for key,bucket in {
        "all":lambda q:True,
        "requested":lambda q:q["asked"],
        "flagged":lambda q:q["state"] in review.ALERTS,
        "additional":lambda q:q["state"] not in review.ALERTS and q["extra"],
        "combined":lambda q:q["state"] in review.ALERTS or q["extra"],
        "neither":lambda q:q["state"] not in review.ALERTS and not q["extra"]
    }.items():
        backlog[key]=count(q for q in records.values() if bucket(q))
    for key in backlog["all"]:
        ensure(backlog["all"][key]==backlog["flagged"][key]+backlog["additional"][key]+backlog["neither"][key],
               "Review queues fail to partition the records")
    ensure(backlog["all"]["missing"]==errors["counts"]["remaining_fn"] and
           backlog["all"]["spurious"]==errors["counts"]["remaining_fp"],"Inconsistent error total")
    return dict(tag=tag,stage="development" if development else "first",
                counts=backlog,alerts=alerts,detail=[q for q in records.values() if
                   q["misses"] or q["spurious"] or q["extra"]])


def build(save=False):
    old=hold.src.collect()[1]
    with hold.source_session():
        new=hold.collect(hold.carrier_index())[1]
    corpora={tag:stress(rows)for tag,rows in [("G",old),("H",new)]}
    work={tag:workload(tag)for tag in ("G","H")}
    work["H-replay"]=workload("H",True)
    result=dict(authority="review_only",issued=0,model_calls=0,post_hoc=True,corpora=corpora,work=work,
                threshold=review.LONG,files={p.name:sg.file_sha(p)for p in
                    [Path(review.__file__),Path(__file__)]})
    target=hold.ROOT/"结构与待核覆盖.json"
    if save:
        ctx.freeze(target,result)
    ensure(sg.pack(ctx.read(target))==sg.pack(result),"Review counts changed")
    for tag,r in corpora.items():
        print(tag,r["files"],r["counts"],r["length_bands"],r["issues"])
    for tag,r in work.items():
        print(tag,[list(r["counts"][k].values())for k in
                  ["all","requested","flagged","additional","combined","neither"]])
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save",action="store_true")
    build(parser.parse_args().save)
