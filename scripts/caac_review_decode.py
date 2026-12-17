"""Post-hoc parser check. Do not overwrite the frozen comparison or make new requests."""
from collections import Counter
import json
import re

import caac_review_score as score

c,sc = score.c, score.sc
SUPPLEMENT = c.OUT/"编号还原补充核对.json"
TAG = re.compile(r"@[0-9]+")


def embedded(text, refs, value, log):
    if isinstance(value,dict):
        return {k:embedded(text,refs,v,log) for k,v in value.items()}
    if isinstance(value,list):
        return [embedded(text,refs,v,log) for v in value]
    if not isinstance(value,str) or not TAG.search(value) or value in text:
        return value
    words, at, start = [], 0, None
    def reject(reason):
        log.append(dict(raw=value,state=reason))
        return value
    for m in TAG.finditer(value):
        if m[0] not in refs:
            return reject("unknown")
        words.append(value[at:m.start()])
        term, n = refs[m[0]]
        hits = c.positions(text,term)
        if type(n) is not int or not 1<=n<=len(hits):
            return reject("bad_occurrence")
        # Every referenced occurrence must imply exactly the same start for the full expression.
        candidate = hits[n-1]-sum(map(len,words))
        if start is not None and candidate!=start:
            return reject("conflicting_positions")
        start = candidate
        words.append(term)
        at = m.end()
    word = "".join(words)+value[at:]
    if start is None or start<0 or not text.startswith(word,start):
        return reject("not_contiguous")
    n = c.positions(text,word).index(start)+1
    log.append(dict(raw=value,state="literal",span=[start,start+len(word),word]))
    return [word,n]


def replay():
    result, audit = c.load(score.RESULT), c.load(score.AUDIT)
    c.require(result["lock"]==c.p.sha(c.LOCK.read_bytes()) and result["ledger"]==c.p.sha(c.DB.read_bytes()),
              "Wrong review")
    old = result["rows"]["C"]
    labels = c.load(c.v.LABELS)
    baseline = c.load(c.v.OUT/"分阶段评分.json")["current"]
    direct = c.load(sc.RESULT)["rows"]
    after, log, flagged, clean = [], {}, [], []
    for s,ref,record,prior,b in zip(c.load(c.v.PANEL)["samples"],labels["samples"],audit,old,direct,strict=True):
        sid, text = s["sample_id"], s["job"]["targets"][0]["text"]
        c.require(sid==ref["sample_id"]==record["sample_id"]==prior["sample_id"]==b["sample_id"],"Pair drift")
        _, info = c.prepare(s["job"],record["draft"])
        frozen = c.decode(text,record["draft"],record["reply"],info)
        c.require(info["refs"]==record["resolver"] and
                  json.loads(json.dumps(score.select(ref,frozen)))==prior, "Review projection drift")
        log[sid] = []
        items = embedded(text,info["refs"],frozen["expanded"],log[sid])
        reply = dict(reply=c.batch.encode(dict(events=items)),usage=dict(finish="stop"))
        parsed = c.decode(text,record["draft"],reply,info)
        row = score.select(ref,parsed)
        c.require(len(row["predicted"])==len(prior["predicted"]), "Lost action")
        for x,y in zip(prior["predicted"],row["predicted"],strict=True):
            c.require(x["kind"]==y["kind"], "Changed kind")
            for field in ("focus",*sc.FIELDS):
                terms = lambda item: [item[field]] if field=="focus" else item[field]
                for raw, expanded in zip(terms(x),terms(y),strict=True):
                    c.require(tuple(raw)==tuple(expanded) or (raw[0]<0 and expanded[0]>=0 and
                              text[expanded[0]:expanded[1]]==expanded[2]), "Illegal edit")
        after.append(row)
        flagged.append(row if info["flagged"] else b)
        clean.append(score.select(ref,parsed,True))
    sets = json.loads(json.dumps(dict(expanded=after,flagged_only=flagged,verified=clean)))
    return dict(analysis="post_hoc",lock=result["lock"],ledger=result["ledger"],log=log,
                counts=dict(Counter(z["state"] for li in log.values() for z in li)),
                stats={k:sc.ev.score.summary(items) for k,items in sets.items()},
                probes={k:sc.probes(labels,items) for k,items in sets.items()},
                delta={k:score.comparison(items,sets["expanded"]) for k,items in
                       (("C",old),("A",baseline),("B",direct))},rows=sets)


if __name__=="__main__":
    data = replay()
    c.batch.write_json(SUPPLEMENT,data)
    print(data["counts"])
    for k,obj in data["stats"].items():
        print(k,[obj[m]["f1"] for m in score.METRICS],sum(t["passed"] for t in data["probes"][k]))
