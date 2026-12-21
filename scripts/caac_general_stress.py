"""Post-study checks with immutable replies. Synthetic whitespace changes are offline only."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
import json
import sqlite3

import caac_general_compare as compare
from caac_general_sources import compact
from caac_general_lock import ctx, sg, ROOT, ensure
from caac_general_eval import ROLES, METRICS, mt, raw_events
import caac_whole_pipeline as pipe

REPORT=ROOT/"09-泛化对照与敏感性.json"


def normalized(x):
    if type(x) is list:
        return [normalized(v) for v in x]
    if type(x) is dict:
        return {k:normalized(v) for k,v in x.items()}
    return compact(x) if type(x) is str else x


def normalize_replies(records):
    return [dict(r,text=sg.pack(normalized(json.loads(r["text"])))) for r in records]


def normalize_ref(ref,text):
    result=deepcopy(ref)
    def shift(v):
        old=sg.span(text,*v)
        a,b=len(compact(text[:old[0]])),len(compact(text[:old[1]]))
        return sg.span(compact(text),a,b,compact(v[2]))
    for event in result:
        event["focus"]=shift(event["focus"])
        for k in ROLES:
            event[k]=[shift(v) for v in event[k]]
    return result


def normalized_sources(sources):
    # No persisted or writable handle to the source graph. Only the shadow copy has different text.
    with closing(sg.readonly()) as original, closing(sqlite3.connect(":memory:")) as shadow:
        ensure(sg.logical_sha(original)==ctx.gate.SOURCE_SHA,"Historical graph changed")
        original.backup(shadow)
        shadow.row_factory=sqlite3.Row
        for ver in sorted({c["T"]["doc_version_id"] for c in sources.values()}):
            rows=shadow.execute("SELECT unit_id,body_text FROM clause WHERE doc_version_id=?",(ver,)).fetchall()
            for uid,body in rows:
                changed=compact(body)
                if changed!=body:
                    shadow.execute("UPDATE clause SET body_text=?,body_sha256=? WHERE unit_id=?",
                                   (changed,sg.digest(changed),uid))
        shadow.commit()
        shadow.execute("PRAGMA query_only=ON")
        result={}
        for s,c in sources.items():
            row=sg.get_clause(shadow,c["T"]["unit_id"])
            result[s]=ctx.case(shadow,row)
            ensure(result[s]["T"]["span"][2]==compact(c["T"]["span"][2]), "Body mapping drift")
        return result


def same_fields(a,b):
    def counts(rows):
        return Counter((sg.pack(x["focus"]),x["kind"],x["mode"],
                        tuple((k,tuple(sorted(map(tuple,x[k])))) for k in ROLES)) for x in rows)
    return counts(a)==counts(b)


def stages(sid,c,pair):
    trial=pipe.infer(c,sid,*pair)
    simple=pipe.infer(c,sid,pair[0])
    pseudo=pipe.infer(c,"unfamiliar-"+sg.digest(sid)[:16],*pair)
    primary,blind=trial["decode"]["primary"],trial["decode"]["blind"]
    def missing(keys,prefix):
        if not keys:
            return {}
        ballots,_=pipe.review.ballots(c,pipe.import_text('{"checks":[]}'),{k:prefix+k for k in keys})
        pipe.references.check_votes(c,ballots)
        return ballots
    merged=pipe.fuse.clause(c,primary,blind,[],missing(trial["rule_ids"],"rule/"),missing(trial["act_ids"],"act/"))
    typed=pipe.typed.retype(merged)
    structured=pipe.structure.process(c,typed,primary)
    projection=mt.projection(trial["case"])
    ensure(same_fields(projection,mt.projection(pipe.project(c,primary,typed))),"Absent vote contract mismatch")
    return dict(whole=raw_events(primary),blind=raw_events(blind),merged=mt.projection(merged),
                typed=mt.projection(typed),structured=mt.projection(structured),final=projection,
                no_blind=mt.projection(simple["case"]),renamed=mt.projection(pseudo["case"]))


def generate():
    prev=ctx.read(compare.REPORT)
    data={}
    for tag,src,records,labels in compare.historical():
        for s,c in src.items():
            if s not in prev["rows"]:
                continue
            data[s]=(c,[records[k][s] for k in ("whole","blind")],labels[s])
    seen={s:c for s,(c,pair,l) in data.items() if s[0]!="G"}
    old=normalized_sources(seen)
    base,refs,normalized_events,shifted={},{},{},{}
    for s,(c,pair,ref) in data.items():
        refs[s]=ref
        base[s]=stages(s,c,pair)
        if s in seen:
            shifted[s]=normalize_ref(ref,c["T"]["span"][2])
            fake=pipe.infer(old[s],s,*normalize_replies(pair))
            normalized_events[s]=mt.projection(fake["case"])
    results={}
    for k in ("G","seen"):
        ids=prev["groups"][k]["sids"]
        methods={name:{s:base[s][name] for s in ids} for name in base[ids[0]]}
        totals=mt.score({s:refs[s] for s in ids},methods)["totals"]
        ensure(all(v==totals[name] for name,v in prev["groups"][k]["totals"].items()),"Study drift")
        diff={name:[s for s in ids if not same_fields(base[s][name],base[s]["final"])]
              for name in ("no_blind","renamed")}
        results[k]=dict(totals=totals,observed_differences=diff)
    baseline=mt.score({s:refs[s] for s in seen},{"original":{s:base[s]["final"] for s in seen}})
    replay=mt.score(shifted,{"compact":normalized_events})
    changed=[s for s in seen if baseline["cases"][s]["original"]!=replay["cases"][s]["compact"]]
    return dict(archive=sg.file_sha(compare.REPORT),posthoc=True,issued=0,live_calls=0,
                interventions=results,whitespace=dict(total=len(old),changed_grades=changed,
                changed_text=sum(c["T"]["span"][2]!=old[s]["T"]["span"][2] for s,c in seen.items()),
                totals=replay["totals"]["compact"],scope="past responses compacted in memory; no new model output"))


if __name__=="__main__":
    x=generate()
    ctx.freeze(REPORT,x)
    for k,v in x["interventions"].items():
        print(k,v["observed_differences"])
        for st,b in v["totals"].items():
            print(st," ".join(str(b[f]["f1"])for f in METRICS))
    z=x["whitespace"]
    print(z["changed_text"],z["changed_grades"],[z["totals"][f]["f1"] for f in METRICS])
