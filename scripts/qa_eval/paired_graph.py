"""Optional structural audit. Read a pair of existing, unpublished Neo4j projections."""
import argparse
from .link_regression import RELEASE
from .paired_protocol import REPORT, locked
from .protocol import CROSS, ROOT, check, fingerprint, load, save_new


def collect(tasks):
    from dotenv import dotenv_values
    from neo4j import READ_ACCESS
    import caac_neo4j_import as neo
    from .link_delta import snapshot
    arms = {}
    with neo.connect(dotenv_values(ROOT/".env")) as driver, driver.session(
            database="neo4j",default_access_mode=READ_ACCESS) as session:
        with session.begin_transaction(timeout=60) as tx:
            for arm,suffix,release,count in (("before","v1",CROSS,1110),("after","v2",RELEASE,3482)):
                edges = snapshot(tx,"caac-clause-links-"+suffix,release)
                check(len(edges)==count,"Projection drift")
                records = {k:[e for e in edges if e["pair"][0] in ids and e["pair"][1] in ids]
                           for k,ids in tasks.items()}
                arms[arm]=dict(release=release,size=count,all_edges=fingerprint(edges),records=records)
    return arms


def goals(cases):
    return {k:[s["unit_id"] for s in c["sources"]] for k,c in cases.items() if k[0] in "GK"}


def verify(cases, rows, measured):
    """Only test existence of the labeled positive edges. Do not derive gold labels from the graph."""
    from .link_regression import REPORT as prior
    baseline=load(prior/"delta.json")
    keys=goals(cases)
    results={}
    for a in ("before","after"):
        block=measured[a]
        check(set(keys)==set(block["records"]) and block["all_edges"]==baseline[a] and
              block["size"]=={"before":1110,"after":3482}[a] and
              block["release"]=={"before":CROSS,"after":RELEASE}[a],"Unknown link snapshot")
        summary={}
        for k,ids in keys.items():
            hits=block["records"][k]
            for edge in hits:
                lo,hi,span=edge["src"]
                x,y,_=edge["pair"]
                check(x in ids and y in ids and rows[x]["body_text"][lo:hi]==span and
                      0<=lo<hi<=len(rows[x]["body_text"]),"Bad link span")
            if cases[k].get("mode")=="negative":
                continue
            steps=[any(tuple(e["pair"])==(x,y,"REFERS_TO") for e in hits)
                   for x,y in zip(ids,ids[1:])]
            summary[k]=dict(edges=steps,complete=all(steps))
        results[a]=summary
    return results


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true",help="Verify both layers in read-only mode")
    args=parser.parse_args()
    data,_=locked()
    cases={c["id"]:c for c in data["cases"]+data["extra"]}
    measured=load(REPORT/"graph.json")
    summary=verify(cases,load(REPORT/"articles.json"),measured)
    if args.live:
        check(fingerprint(collect(goals(cases)))==fingerprint(measured),"Different live snapshot")
    for a,v in summary.items():
        print(a,sum(d["complete"] for d in v.values()),len(v))


if __name__=="__main__":
    main()
