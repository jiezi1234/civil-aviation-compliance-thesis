"""Descriptive attribution only. Never alter G predictions, gold labels or strict scores."""
from collections import Counter, defaultdict

import caac_general_score as study
import caac_whole_metrics as mt
from caac_general_lock import ctx, sg, ROOT, ensure
from caac_general_eval import ROLES, METRICS, old, signature

REPORT=ROOT/"09-误差定位.json"
key=mt.oe.action
REASONS=("类别不同","动作边界交叠","仅在备选项","仅在动作短语","在其他证据","未见对应位置")


def overlaps(x,y):
    return x is not None and y is not None and max(x[0],y[0])<min(x[1],y[1])


def covers(x,y):
    return x is not None and x[0]<=y[0]<y[1]<=x[1]


def groups(data):
    """Trace whether a missing predicate was inside the primary channel's evidence."""
    return {
        "仅在备选项":[v for r in data["rules"] for a in r["acts"] for v in a["alt"]],
        "仅在动作短语":[a["b"] for r in data["rules"] for a in r["acts"] if a["b"]],
        "在其他证据":([v for r in data["rules"] for k in ("cond","s") for v in r[k]]
                   + [x[0] for r in data["rules"] for x in r["exc"]]
                   + [x for r in data["rules"] for a in r["acts"] for k in ("time","docs","to") for x in a[k]])}


def absent(ref, actual, primary):
    h=ref["focus"]
    locations=[e["focus"] for e in actual]
    if h in locations:
        return REASONS[0],h
    for x in locations:
        if overlaps(h,x):
            return REASONS[1],x
    for label,proposals in groups(primary).items():
        for x in proposals:
            if covers(x,h):
                return label,x
    return REASONS[-1],None


def recount(expected, observed):
    left,right=old.units(expected),old.units(observed)
    joint=set(left["action"]) & set(right["action"])
    safe=old.compare([x for x in left["relation"] if x[0] in joint],
                     [x for x in right["relation"] if x[0] in joint])
    cases = {}
    for field in ROLES:
        cases[field]=old.compare([x for x in left[field] if x[0] in joint],
                                 [x for x in right[field] if x[0] in joint])
    cascade=old.compare([x for x in left["relation"] if x[0] not in joint],
                        [x for x in right["relation"] if x[0] not in joint])
    return dict(aligned=safe,unmatched=cascade,**cases)


def term_type(event,trial,field,value):
    terms=[u for item in trial for u in item[field]]
    if any(overlaps(value,x) for x in terms):
        return "同角色区间交叠"
    if any(value[2]==x[2] for x in terms):
        return "同角色同词异位"
    if any(overlaps(value,x) for item in trial for f in ROLES if f!=field for x in item[f]):
        return "其他角色覆盖"
    return "未找到同位角色"


def case(s,ref,actual,primary,blind):
    ensure(len({key(r) for r in ref})==len(ref),"Repeated reference key")
    left={key(r):r for r in ref}
    present=defaultdict(list)
    for i,e in enumerate(actual):
        present[key(e)].append(i)
    used=set()
    details=[]
    for expected in ref:
        anchor=key(expected)
        row=dict(focus=expected["focus"],kind=expected["kind"],mode=expected["mode"],index=None,
                 also_blind=any(key(x)==anchor for x in blind))
        ids=present[anchor]
        if not ids:
            reason,loc=absent(expected,actual,primary)
            row.update(state="动作未对齐",reason=reason,trace=loc)
        else:
            i=max(ids,key=lambda j:(signature(expected)==signature(actual[j]),
                                    signature(expected)[0]==signature(actual[j])[0],
                                    mt.oe.metrics([expected],[actual[j]])["relation"]["tp"],-j))
            used.add(i)
            item=actual[i]
            row.update(index=i,predicted_mode=item["mode"],mode_same=item["mode"]==expected["mode"])
            fields,missing,extra=[],[],[]
            for field in ROLES:
                targ,obs=Counter(map(tuple,expected[field])),Counter(map(tuple,item[field]))
                if targ!=obs:
                    fields.append(field)
                for v in sorted((targ-obs).elements()):
                    missing.append(dict(field=field,value=list(v),type=term_type(expected,[item],field,v)))
                for v in sorted((obs-targ).elements()):
                    extra.append(dict(field=field,value=list(v),type=term_type(item,[expected],field,v)))
            row.update(state="角色有差异" if fields else "完整匹配",fields=fields,missing=missing,extra=extra)
        details.append(row)
    other=[]
    for i,e in enumerate(actual):
        if i not in used:
            other.append(dict(index=i,focus=e["focus"],kind=e["kind"],
                              reason="同位重复" if key(e) in left else "空参考多报" if not ref else
                              "类别不同" if any(e["focus"]==r["focus"] for r in ref) else
                              "边界交叠" if any(overlaps(e["focus"],r["focus"]) for r in ref) else "其他多报"))
    return dict(sid=s,rows=details,extra=other,relations=recount(ref,actual))


def links(labels,methods):
    def slots(events,metric):
        return Counter((s,part) for s,rows in events.items() for part in old.units(rows)[metric])
    output={}
    for metric in METRICS:
        target=slots(labels,metric)
        sets={k:slots(v,metric)&target for k,v in methods.items()}
        counts={k:sum(x.values()) for k,x in sets.items()}
        both=sum((sets["whole"]&sets["blind"]).values())
        one=sum((sets["whole"]|sets["blind"]).values())
        n=sum(target.values())
        output[metric]=dict(n=n,hits=counts, shared=both, either=one, neither=n-one,
                            raw_to_final_lost=sum((sets["whole"]-sets["final"]).values()),
                            raw_to_final_gained=sum((sets["final"]-sets["whole"]).values()),
                            primary_only=counts["whole"]-both,blind_only=counts["blind"]-both)
    return output


def contribution(data,labels,outputs,report):
    stages={"whole":outputs["whole"]}
    for k in ("merged","typed","unchecked"):
        stages[k]={s:d[k] for s,d in data["intermediate"].items()}
    stages["final"]=outputs["final"]
    stages["blind"]=outputs["blind"]
    values=mt.score(labels,stages)["totals"]
    ensure(all(values[n]==report["grades"]["totals"][n] for n in outputs),"Endpoint mismatch")
    return dict(counts=links(labels,stages),stages=values)


def generate():
    data=ctx.read(study.pred.PREDICTED)
    report=ctx.read(study.REPORT)
    labels={x["sample_id"]:x["reference"] for x in ctx.read(study.reference.REFERENCE)["samples"]}
    methods=study.events(data)
    records={}
    for sid,ref in labels.items():
        records[sid]=case(sid,ref,methods["final"][sid],data["decoded"][sid]["primary"],methods["blind"][sid])
    details=[x for d in records.values() for x in d["rows"]]
    extras=[x for d in records.values() for x in d["extra"]]
    selected=[x for x in details if x["index"] is not None]
    matched=[x for x in selected if x["state"]=="完整匹配"]
    total=report["grades"]["totals"]["final"]
    ensure(len(details)==report["references"] and len(selected)==total["action"]["tp"]
           and len(extras)==total["action"]["fp"] and len(matched)==total["complete"]["tp"],"Action accounting")
    roles=mt.oe.aggregate(d["relations"] for d in records.values())
    ensure(all(roles["aligned"][k]+roles["unmatched"][k]==total["relation"][k] for k in ("tp","fp","fn")),
           "Relation accounting")
    names=("missing","extra")
    errors={name:dict(Counter(v["type"] for x in selected for v in x[name])) for name in names}
    duplicate=sum(x["reason"]=="同位重复" for x in extras)
    if not duplicate:
        ensure(sum(errors["missing"].values())==roles["aligned"]["fn"] and
               sum(errors["extra"].values())==roles["aligned"]["fp"],"Argument audit")
    strata={}
    for entry in ctx.read(study.driver.sample.PANEL)["entries"]:
        sid=entry["id"]
        for label in (("context" if entry["context"] else "alone"),
                      ("short" if entry["size"]<=100 else "medium" if entry["size"]<=200 else "long"),
                      ("empty" if not labels[sid] else "1-3" if len(labels[sid])<=3 else "4-7" if len(labels[sid])<=7 else "8+")):
            strata.setdefault(label,[]).append(sid)
    summary=dict(reference=report["references"],outcomes=dict(Counter(x["state"] for x in details)),
                 absence=dict(Counter(x["reason"] for x in details if x["index"] is None)),
                 surplus=dict(Counter(x["reason"] for x in extras)),
                 blind_restores=sum(x["also_blind"] for x in details if x["index"] is None),
                 fields=dict(Counter(k for x in selected for k in x["fields"])),
                 modes=dict(Counter(x["mode"]+"→"+x["predicted_mode"] for x in selected if not x["mode_same"])),
                 duplicates=duplicate, arguments=roles, term_attribution=errors,
                 full_wrong_mode=sum(not x["mode_same"] for x in matched))
    groups={k:dict(ids=v,totals=mt.score({s:labels[s] for s in v},methods)["totals"]) for k,v in strata.items()}
    return dict(outcome_sha=sg.file_sha(study.REPORT), status="exploratory_only", summary=summary,
                stages=contribution(data,labels,methods,report), groups=groups,cases=records)


if __name__=="__main__":
    obj=generate()
    ctx.freeze(REPORT,obj)
    print({k:v for k,v in obj["summary"].items() if k!="arguments"})
    print(obj["stages"]["counts"])
