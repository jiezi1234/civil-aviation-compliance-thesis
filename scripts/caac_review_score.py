"""Paired C vs A and B on Q. Preserve unresolved events in the primary comparison."""
import asyncio
from collections import Counter
import json

import caac_review_pass as c

sc, load, require = c.sc, c.load, c.require
ev = sc.ev
RESULT = c.OUT/"方案C对照统计.json"
AUDIT = c.OUT/"证据定位与复核记录.json"
METRICS = ("action","relation","complete")


def select(ref, pred, gate=False):
    slots = {i:None for i,alerts in enumerate(pred["alerts"]) if not (gate and alerts)}
    for n, i in enumerate(slots):
        slots[i] = n
    events = [pred["predicted"][i] for i in slots]
    groups = [dict(g,event=slots[g["event"]]) for g in pred["groups"] if g["event"] in slots]
    return dict(sc.evaluate(ref, events),groups=groups)


def comparison(old, new):
    pairs = {k:sc.paired(old,new,k) for k in METRICS}
    delta = ev.audit.v10.old.prev.changes(old,new)
    direction = Counter()
    by_file = {}
    for x,y in zip(old,new,strict=True):
        require(x["sample_id"]==y["sample_id"], "Unpaired rows")
        l,r = [e["scores"]["relation"]["f1"] for e in (x,y)]
        label = "undefined" if None in (l,r) else "higher" if r>l else "lower" if r<l else "same"
        direction[label] += 1
        by_file[x["sample_id"]] = dict(direction=label,**ev.audit.v10.old.prev.changes([x],[y]))
    return dict(paired=pairs,changes=delta,directions=dict(direction),by_file=by_file)


def analyze(reviews, usage):
    lock = load(c.LOCK)
    direct = load(sc.RESULT)
    base = load(c.v.OUT/"分阶段评分.json")["current"]
    refs = load(c.v.LABELS)
    panel = load(c.v.PANEL)["samples"]
    before = direct["rows"]
    stages = dict(A=base,B=before,C=[],flagged_only=[],verified=[],draft_verified=[])
    records = []
    for sample,ref,a,b,entry in zip(panel,refs["samples"],base,before,reviews,strict=True):
        sid, body, info, rec = entry
        require(sample["sample_id"]==ref["sample_id"]==a["sample_id"]==b["sample_id"]==sid,
                "Sample order changed")
        require((sid in lock["flagged"]) == info["flagged"], "Flag selection drift")
        data = json.loads(body["messages"][1]["content"])
        text = data["text"]
        require(text == sample["job"]["targets"][0]["text"],"Changed source")
        initial = c.decode(text,data["draft"],dict(reply=None),info)
        initial["fallback"] = None
        final = c.decode(text,data["draft"],rec,info)
        require(json.loads(json.dumps(initial["predicted"]))==b["predicted"],"Draft changed")
        require(select(ref,initial)["scores"]==b["scores"] and sc.evaluate(ref,a["predicted"])["scores"]==a["scores"],
                "Baseline scoring changed")
        current = select(ref,final)
        stages["C"].append(current)
        stages["flagged_only"].append(current if info["flagged"] else b)
        stages["verified"].append(select(ref,final,True))
        stages["draft_verified"].append(select(ref,initial,True))
        records.append(dict(sample_id=sid,flagged=info["flagged"],choices=info["choices"],
                            resolver=info["refs"],draft=data["draft"],input_alerts=info["alerts"],
                            reply=rec,review=final))
    require(len(records)==24, "Panel truncated")
    stages = json.loads(json.dumps(stages,ensure_ascii=False))
    stats = {k:ev.score.summary(r) for k,r in stages.items()}
    require(stats["A"]==direct["hybrid"] and stats["B"]==direct["direct"],"A/B mismatch")
    for field in (*METRICS,*sc.FIELDS):
        require(len({s[field]["tp"]+s[field]["fn"] for s in stats.values()})==1,"Denominator drift")
    probes = {k:sc.probes(refs,r) if k!="A" else direct["hybrid_probes"] for k,r in stages.items()}
    require(probes["B"]==direct["probes"],"Changed B probes")
    comparisons = {a+"_to_"+b:comparison(stages[a],stages[b]) for a,b in [
                   ("A","C"),("B","C"),("A","flagged_only"),("flagged_only","C")]}
    batches = {}
    for group in (True,False):
        ids = [i for i,t in enumerate(records) if t["flagged"]==group]
        if ids:
            batches["flagged" if group else "clean"] = dict(
                samples=[records[i]["sample_id"] for i in ids],
                scores={k:ev.score.summary([s[i] for i in ids]) for k,s in stages.items()})
    sections = {}
    for k in ("section","group"):
        sections[k] = {}
        for val in sorted({s[k] for s in panel}):
            ids = [i for i,s in enumerate(panel) if s[k]==val]
            sections[k][val] = dict(n=len(ids), scores={t:ev.score.summary([stages[t][i] for i in ids])
                                                      for t in ("A","B","C")})
    chosen = [r["reply"]["usage"] for r in records if r["flagged"] and r["reply"]["reply"] is not None]
    cost = sum(c.flash.cost(u["input"],u["output"],u["hits"]) for u in chosen)
    usage_data = dict(A=direct["hybrid_usage"],B=direct["usage"],review=usage,
                      full_peak_yuan=round(usage["peak_yuan"]+lock["draft_cost"]/c.flash.SCALE,8),
                      flagged_replay_yuan=(lock["draft_cost"]+cost)/c.flash.SCALE)
    evidence = {}
    for stage in ("B","C"):
        arr = stages[stage]
        invalid = Counter(key for row in arr for e in row["predicted"] for key in ("focus",*sc.FIELDS)
                          for term in ([e[key]] if key=="focus" else e[key]) if term[0]<0)
        alerts = [r["input_alerts"] if stage=="B" else r["review"]["alerts"] for r in records]
        evidence[stage] = dict(unlocated=dict(invalid),invalid_kind=sum(e["kind"]=="invalid" for row in arr
                                for e in row["predicted"]),flagged_files=sum(any(x) for x in alerts),
                                flagged_events=sum(bool(z) for x in alerts for z in x),
                                reasons=dict(Counter(t for x in alerts for z in x for t in z)))
    summary = dict(lock=c.p.sha(c.LOCK.read_bytes()),ledger=c.p.sha(c.DB.read_bytes()),
                   fallback={r["sample_id"]:r["review"]["fallback"] for r in records if r["review"]["fallback"]},
                   stats=stats,probes=probes,comparisons=comparisons,batches=batches,breakdown=sections,
                   evidence=evidence,usage=usage_data,rows={k:r for k,r in stages.items() if k not in ("A","B")})
    return summary,records


if __name__=="__main__":
    result,records = analyze(*asyncio.run(c.run()))
    c.batch.write_json(RESULT,result)
    c.batch.write_json(AUDIT,records)
    print("fallback",result["fallback"])
    for k,stats in result["stats"].items():
        print(k, [stats[m]["f1"] for m in METRICS],sum(x["passed"] for x in result["probes"][k]))
    print("usage", result["usage"]["review"])
