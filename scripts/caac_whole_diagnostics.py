"""Explain literal score differences without changing the scored output or the references."""
from collections import Counter

import caac_whole_graph as graph
import caac_whole_layers as layers
from caac_whole_archive import ctx, sg, ensure, mt, V, W, transfer, ROOT, REPORT

OUT=ROOT/"逐项差异与限定范围.json"
ROLES=tuple(mt.oe.old_score.ROLES)


def labels(cases):
    source={s:{"T":v["source"]} for s,v in cases.items()}
    return {**mt.reference(mt.fourth.LABELS,mt.LABEL,source),
            **mt.reference(V.REFERENCE,mt.V,source),
            **mt.reference(W.LABELS,transfer.SEALS[W.LABELS],source)}


def delta(a,b):
    return [list(v) for v in sorted((Counter(map(tuple,a))-Counter(map(tuple,b))).elements())]


def align_span(span,card,extra):
    """Locate supporting text in alternate fields. Containment does not imply entailment."""
    refs=[]
    def item(kind,path):
        if path and path[0]<=span[0] and path[1]>=span[1]:
            refs.append(dict(kind=kind,span=path,match="identical" if path==span else "contained"))
    for p in (card["scope"].get("parent") or {}).get("conditions",[]):
        item("possible_parent",p)
    for q in card["embedded"]:
        item(q["type"],q["mention"])
    for m in card["amounts"]:
        item("measure",m["span"])
    for q in extra.get("qualified",[]):
        item("group_head",q["head"])
        item("qualified_group",q["qualified"])
    for q in extra.get("related",[]):
        item(q["kind"],q["proof"])
    for b in card["bodies"]:
        item("body",b)
    return refs


def compare(c,reference,extra):
    projected=mt.projection(c)
    key=mt.oe.action
    expected={key(x):x for x in reference}
    ensure(len(reference)==len(expected) and len(set(map(key,projected)))==len(projected),
           "Cannot resolve duplicate action anchors by row order")
    results={}
    for card,ev in zip(c["cards"],projected,strict=True):
        uid=card["id"]
        ref=expected.pop(key(ev),None)
        record=dict(focus=ev["focus"],status="extra",fields={})
        if ref:
            for name in ROLES:
                missing,added=delta(ref[name],ev[name]),delta(ev[name],ref[name])
                if missing or added:
                    record["fields"][name]=dict(missing=[dict(span=p,elsewhere=align_span(p,card,extra.get(uid,{})))
                                                         for p in missing],added=added)
            record["status"]="partial" if record["fields"] else "exact"
        results[uid]=record
    absent=[]
    for ref in expected.values():
        hits=[]
        for item in c["cards"]:
            matches=align_span(ref["focus"],item,extra.get(item["id"],{}))
            if matches:
                hits.append(dict(id=item["id"],matches=matches))
        absent.append(dict(focus=ref["focus"],kind=ref["kind"],elsewhere=hits))
    count=Counter(x["status"] for x in results.values())
    score=mt.oe.metrics(reference,projected)
    ensure((count["exact"], count["partial"], count["extra"], len(absent))==
           (score["complete"]["tp"],score["action"]["tp"]-score["complete"]["tp"],
            score["action"]["fp"],score["action"]["fn"]),"Unreconciled anchor differences")
    return dict(items=results,absent=absent,counts=dict(count,absent=len(absent)),
                exact=score["complete"]["tp"],total=len(reference))


def build():
    data=graph.load()
    cases=data["cases"]
    # Only after generating the additional evidence views do we load the comparison labels.
    extra={s:layers.view(c) for s,c in cases.items()}
    refs=labels(cases)
    meta=ctx.read(REPORT)
    ensure(meta["sealed_claims"]==graph.digest(data),"Scored archive changed")
    rows={}
    groups={}
    for sid,c in cases.items():
        if sid in refs:
            diff=compare(c,refs[sid],extra[sid])
            summary=meta["grades"][sid[0].lower()+"_replay"]["cases"][sid]["replay"]
            ensure(mt.oe.metrics(refs[sid],mt.projection(c))==summary,"Per-clause metric changed")
            groups.setdefault(sid[0],Counter()).update(diff["counts"])
        else:
            ensure(sid.startswith("U"),"Missing scored clause")
            diff=None
        rows[sid]=dict(differences=diff,additional_scope=extra[sid])
    return dict(cases=rows,archive_sha256=graph.ARCHIVE_SHA,counts={k:dict(v) for k,v in groups.items()},
                authority="diagnostic_only",reference_authority="assistant_only",published=0)


if __name__=="__main__":
    result=build()
    sg.save(OUT,result)
    print(result["counts"])
