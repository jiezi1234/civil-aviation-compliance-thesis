"""Read-only audit of the published Q panel. No new inference, label changes or graph writes."""
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
import re
import sqlite3

import pymupdf
from lxml import html

import caac_fourth_report as fourth
import caac_role_run as rr

ev,p,v = fourth.ev, fourth.p, fourth.v
require = ev.require
DATA = p.DATA/"2026-12-15"
OUT = p.DATA/"readiness-audit-v1"
FILE = OUT/"方案A诊断.json"
FIELDS = tuple(p.LISTS[:-1])
ROLE = dict(执行="actors",接收="recipients",被处理="recipients",材料="materials",
            条件="conditions",例外="exceptions",时间="times")
EDGE = dict(执行=("RESPONSIBLE","ENFORCED_BY"),接收=("NOTIFIES",),被处理=("TARGETS_PARTY",),
            材料=("USES_MATERIAL",),条件=("REQUIRES_CONDITION",),例外=("EXCEPT_WHEN",))


def digest(file):
    with file.open("rb") as handle:
        return hashlib.file_digest(handle,"sha256").hexdigest()


def read(file):
    return json.loads(file.read_bytes())


def fold(text):
    return re.sub(r"\s+","",text)


def source(sample,unit):
    path = DATA/sample["path"]
    body = sample["job"]["targets"][0]["text"]
    require(unit["body_text"]==body and unit["file_sha256"]==sample["file_sha256"] and
            unit["path"]==sample["path"] and unit["body_sha256"]==sample["job"]["targets"][0]["body_sha256"],
            "Source changed")
    if path.suffix==".html":
        raw = html.fromstring(path.read_bytes().decode("utf8")).text_content()
        cleaned = raw
    else:
        with pymupdf.open(path) as doc:
            pages = [doc[i-1].get_text() for i in range(sample["page_start"],sample["page_end"]+1)]
        raw = "".join(pages)
        cleaned = "".join(re.sub(r"(?m)^\s*(?:—\s*\d+\s*—|\d+)\s*$","",t) for t in pages)
    target = fold(body)
    if target in fold(raw):
        return "whitespace"
    if target in fold(cleaned):
        return "page_number"
    # Report only, do not normalize the corpus. A known PDF glyph can be checked on the page image.
    if target.replace("，","９") in fold(cleaned) and "，" in target:
        return "glyph_check"
    return "unmatched"


def corpus(panel):
    with closing(sqlite3.connect(v.pp.DB.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        units = [dict(x) for x in db.execute("SELECT * FROM units ORDER BY unit_id")]
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    idx = {u["unit_id"]:u for u in units}
    docs = {(u["path"],u["file_sha256"]) for u in units}
    hashes = {f:digest(DATA/f) if (DATA/f).is_file() else None for f,_ in sorted(docs)}
    bad_docs = [f for f,w in sorted(docs) if hashes[f]!=w]
    bad_units = [u["unit_id"] for u in units if p.sha(u["body_text"].encode("utf8"))!=u["body_sha256"]]
    require(integrity=="ok" and len(idx)==len(units) and not bad_docs and not bad_units,"Source integrity")
    rows = {s["sample_id"]:source(s,idx[s["job"]["targets"][0]["unit_id"]]) for s in panel}
    counts = Counter("under30" if n<30 else "30to205" if n<=205 else "206to700" if n<=700 else "over700"
                     for n in map(lambda u:len(u["body_text"]),units))
    by_hash, versions = defaultdict(list), defaultdict(list)
    for u in units:
        by_hash[u["body_sha256"]].append(u)
        versions[u["doc_version_id"]].append(u)
    repeats = [li for li in by_hash.values() if len({u["source_id"] for u in li})>1]
    pairs = Counter(tuple(sorted({u["doc_version_id"] for u in li})) for li in repeats)
    def info(k):
        meta = versions[k][0]
        return dict(version=k,source=meta["source_id"],title=meta["title"],n=len(versions[k]))
    duplicates = dict(groups=len(repeats),rows=sum(map(len,repeats)),
                      panel=sum(len(by_hash[s["job"]["targets"][0]["body_sha256"]])>1 for s in panel),
                      common=[dict(n=n,versions=[info(k) for k in ks]) for ks,n in pairs.most_common()])
    return dict(units=len(units),files=len(docs),versions=len(versions),duplicates=duplicates,
                version_labels=len({(u["doc_version_id"],u["label"]) for u in units}),
                sources=len({u["source_id"] for u in units}),bad_docs=bad_docs,bad_units=bad_units,
                integrity=integrity,approved=sum(u["review_status"]=="approved" for u in units),
                lengths=dict(counts),section=dict(Counter(u["section"] for u in units)),
                cross_page=sum(u["page_start"]!=u["page_end"] for u in units),
                sample_match=rows,summary=dict(Counter(rows.values())),
                planned=read(p.DATA/"input-plan-v1/离线统计.json")["corpus"])


def anchor(event):
    return (event["kind"],tuple(event["focus"]))


def term(t):
    return (t["start"],t["end"],t["text"])


def rels(events):
    return Counter((anchor(e),k,tuple(t)) for e in events for k in FIELDS for t in e[k])


def match(gold,actual):
    return dict(tp=sum((gold & actual).values()),fp=sum((actual-gold).values()),fn=sum((gold-actual).values()))


def scores(ref, events):
    def keys(seq):
        return dict(action=Counter(anchor(e) for e in seq),relation=rels(seq),
                    complete=Counter((anchor(e),tuple((k,tuple(sorted(map(tuple,e[k])))) for k in FIELDS))
                                     for e in seq))
    gold, pred = keys(ref), keys(events)
    return {k:match(gold[k],pred[k]) for k in gold}


def input_audit(job,initial,record,replies):
    inv = rr.rc.inventory(job,initial)
    if record is None:
        require(not inv["slots"],"Missing role request")
        links, ids = [], []
    else:
        require(rr.batch.fingerprint(inv)==record["signature"] and record["state"]=="success","Inventory mismatch")
        sid = record["sample_id"]
        request = rr.flash.payload(rr.messages(job,inv),1900)
        key = rr.batch.fingerprint([rr.flash.URL,sid,"roles",request])
        require(len(record["rounds"])==1 and record["rounds"][0]["key"]==key,"Request mismatch")
        raw = replies[key]
        links, errors = rr.parse(job,inv,raw)
        require(not errors and links==record["links"],"Replay mismatch")
        ids = [type(t).__name__ for k,li in json.loads(raw).items() if k in ("links","pending") for t,_,_ in li]
    slots = {i:(s["kind"],(s["start"],s["end"],s["verb"])) for i,s in inv["slots"].items()}
    offered = {term(x) for x in inv["candidates"].values()}
    selected = Counter((slots[x["slot"]],ROLE[x["role"]],term(x)) for x in links
                       if x["role"] in ROLE and not x["pending"])
    pending = {(slots[x["slot"]],ROLE[x["role"]],term(x)) for x in links
               if x["role"] in ROLE and x["pending"]}
    return slots,offered,selected,pending,ids


def explain(ref, final, admitted, slots, offered, selected, pending, text, decisions):
    """Allocate FN once by the first observed mismatch, without assigning a unique causal fault."""
    gold, pred, graph = rels(ref), rels(final), rels(admitted)
    require(max(gold.values(),default=0)<=1,"Repeated identical reference")
    require(not (graph-pred),"Not a subset")
    acts = {anchor(e) for e in final}
    audit = []
    for edge in gold:
        a,field,t = edge
        if edge in pred:
            step = "kept" if edge in graph else "withheld"
        elif a not in acts:
            step = "action"
        elif a not in slots.values():
            step = "no_slot"
        elif edge in selected:
            step = "dropped"
        elif edge in pending:
            step = "pending"
        elif t in offered:
            step = "offered"
        elif len(rr.rc.actions.occurrences(text,t[2]))==1:
            step = "literal"
        else:
            step = "unselectable"
        evidence = [dict(status=d["status"],reason=d["reason"],role=d["role"]) for d in decisions
                    if slots.get(d.get("slot"))==a and term(d)==t]
        audit.append(dict(head=a,field=field,term=t,stage=step,provided=a in slots.values(),
                          offered=t in offered,chosen=edge in selected,decisions=evidence))
    return audit


def count_by_stage(entries):
    return dict(Counter(z["stage"] for z in entries))


def loose(ref, actual):
    """Sensitivity only. Match same types and any overlap at both ends, independently per edge."""
    left, right = list(rels(ref).elements()), list(rels(actual).elements())
    def overlap(x,y):
        return max(x[0],y[0])<min(x[1],y[1])
    choices = [[j for j,(b,h,u) in enumerate(right)
                if h==k and a[0]==b[0] and overlap(a[1],b[1]) and overlap(t,u)] for a,k,t in left]
    used = {}
    def try_one(i,seen):
        for j in choices[i]:
            if j not in seen:
                seen.add(j)
                if j not in used or try_one(used[j],seen):
                    used[j]=i
                    return True
        return False
    n = sum(try_one(i,set()) for i in range(len(left)))
    return dict(tp=n,fp=len(right)-n,fn=len(left)-n)

def projection(g, samples, graph_rows, refs):
    """Trace each of the six role types into the actual JSON edge or node attribute."""
    graph = g["graph"]
    nodes = {n["node_id"]:n for n in graph["nodes"]}
    edges = graph["edges"]
    evidence = {s["evidence_id"]:s for s in graph["evidence"]}
    source = {s["job"]["targets"][0]["unit_id"]:s["job"]["targets"][0] for s in samples}
    srcid = {s["job"]["targets"][0]["unit_id"]:s["sample_id"] for s in samples}
    for v in evidence.values():
        seg = source[v["unit_id"]]
        require(seg["start"]==0 and v["body_sha256"]==seg["body_sha256"] and
                seg["text"][v["start_offset"]:v["end_offset"]]==v["quote"],"Evidence drift")
    for e in edges:
        require(e["from_node_id"] in nodes and e["to_node_id"] in nodes,"Orphan edge")
    for t in [*nodes.values(),*edges]:
        require(t["evidence_ids"] and set(t["evidence_ids"])<=evidence.keys(),"No evidence")
    action_index = g["action_nodes"]
    src = {}
    for e in edges:
        if e["relation_type"]=="STATES":
            unit = nodes[e["from_node_id"]]["attributes"]["unit_id"]
            require(e["to_node_id"] not in src, "Multiple source clauses")
            src[e["to_node_id"]] = srcid[unit]
    require(set(src)==set(action_index.values()),"Unknown action")
    visible = defaultdict(list)
    side,missing = defaultdict(Counter),[]
    for aid,nid in action_index.items():
        a = g["actions"][aid]
        attrs = nodes[nid]["attributes"]
        sid = src[nid]
        require(attrs["action_text"]==a["focus"]["text"],"Changed action text")
        item = dict(kind="后果" if attrs["kind"]=="consequence" else "要求",
                    focus=term(a["focus"]),**{k:[] for k in FIELDS})
        for x in g["roles"]:
            if x["action_id"]!=aid or not x.get("field"):
                continue
            k = x["field"].split("[")[0]
            if k not in FIELDS:
                continue
            require(x["sample_id"]==sid and k==ROLE[x["role"]],"Inconsistent side table")
            tup = term(x)
            side[sid][anchor(item),k,tup] += 1
            if k=="times":
                ok = attrs.get("timing",{}).get("source_text")==x["text"]
            else:
                ok = False
                for e in edges:
                    if (e["from_node_id"]!=nid or e["relation_type"] not in EDGE[x["role"]]
                            or x["evidence_id"] not in e["evidence_ids"]):
                        continue
                    target = nodes[e["to_node_id"]]["attributes"]
                    if x["text"] in (target.get("name"),target.get("description"),e["attributes"].get("source_term")):
                        ok = True
                        break
            if ok:
                item[k].append(tup)
            else:
                missing.append(dict(sample=sid,action=anchor(item),role=k,term=tup))
        visible[sid].append(item)
    tally = defaultdict(Counter)
    per_sample = {}
    for r,ref in zip(graph_rows,refs,strict=True):
        sid = r["sample_id"]
        require(Counter(map(anchor,visible[sid]))==Counter(map(anchor,r["predicted"])),"Action mapping")
        require(side[sid]==rels(r["predicted"]),"Role mapping")
        measures = scores(ref["reference"],visible[sid])
        per_sample[sid] = measures
        for k,z in measures.items():
            tally[k].update(z)
    return dict(nodes=len(nodes),edges=len(edges),spans=len(evidence),status=graph["review_status"],
                node_types=dict(Counter(n["node_type"] for n in nodes.values())),
                edge_types=dict(Counter(e["relation_type"] for e in edges)),samples=sorted(set(src.values())),
                excluded=sorted(set(srcid.values())-set(src.values())),missing=missing,
                scores=dict(tally),per_sample=per_sample,visible=dict(visible))


def available_fields(ref, actual):
    """Exact sets for question components. Only positive reference questions are counted."""
    out = defaultdict(Counter)
    for r in ref:
        found = [e for e in actual if anchor(e)==anchor(r)]
        for k in FIELDS:
            truth = Counter(map(tuple,r[k]))
            if not truth:
                continue
            out[k]["expected"] += 1
            if len(found)==1:
                out[k]["action_ok"] += 1
                pred = Counter(map(tuple,found[0][k]))
                if truth==pred:
                    out[k]["exact"] += 1
                elif not pred:
                    out[k]["empty"] += 1
                else:
                    out[k]["different"] += 1
    return dict(out)


def data():
    panel = read(v.PANEL)["samples"]
    refs = read(v.LABELS)["samples"]
    rows = fourth.read("分阶段评分")
    orig = fourth.read("动作证据")
    base = rr.by_job(orig)
    role_replies = {r["sample_id"]:r for r in fourth.read("角色记录")}
    action_replies = {r["sample_id"]:r for r in fourth.read("动作记录")}
    bundle = fourth.read("主体与条件证据")
    graph = fourth.read("候选子图")
    report = fourth.read("独立评估统计")
    require(len(panel)==len(refs)==24 and report["lock"]==digest(v.LOCK),"Panel drift")
    for f,sha in read(v.LOCK)["files"].items():
        require(digest(p.ROOT/f)==sha,"Frozen file changed: "+str(f))
    for f,sha in report["ledgers"].items():
        require(digest(v.OUT/f)==sha,"Ledger changed")
    dataset = corpus(panel)
    proj = projection(graph,panel,rows["graph"],refs)
    with closing(rr.read_db(v.OUT/"roles.sqlite3")) as db:
        replies = {r["id"]:r["reply"] for r in db.execute("SELECT id,reply FROM calls WHERE state='success'")}
    require(len(replies)==len(role_replies),"Request count")
    audit,raw_counts,reference_counts = {},Counter(),Counter()
    selectors,loose_counts = Counter(),defaultdict(Counter)
    questions = {k:defaultdict(Counter) for k in ("current","graph","visible")}
    for i,(s,ref) in enumerate(zip(panel,refs,strict=True)):
        sid,job = s["sample_id"],s["job"]
        reference = ref["reference"]
        require(sid==ref["sample_id"] and len(job["targets"])==1,"Wrong target")
        text = job["targets"][0]["text"]
        for r in reference:
            for a,b,w in [r["focus"]]+[t for k in FIELDS for t in r[k]]:
                require(text[a:b]==w,"Reference mismatch")
        for stage,stage_rows in rows.items():
            example = stage_rows[i]
            require(example["sample_id"]==sid, "Shifted rows")
            recounted = scores(reference,example["predicted"])
            for k,vals in recounted.items():
                require(all(example["scores"][k][m]==n for m,n in vals.items()),"Independent recount mismatch")
        final,admitted = [rows[k][i]["predicted"] for k in ("current","graph")]
        slots,terms,chosen,pending,ids = input_audit(job,base[job["job_id"]],role_replies.get(sid),replies)
        selectors.update(ids)
        decisions = [x for x in bundle["role_decisions"] if x["sample_id"]==sid]
        details = explain(reference,final,admitted,slots,terms,chosen,pending,text,decisions)
        raw_counts.update(match(rels(reference),chosen))
        offered_heads = {(d["a"],d["b"],d["word"]) for d in action_replies[sid]["candidates"].values()}
        heads = []
        for e in reference:
            a = anchor(e)
            flags = dict(in_candidates=a[1] in offered_heads,slot=a in slots.values(),
                         initial=a in map(anchor,rows["initial"][i]["predicted"]),
                         current=a in map(anchor,final),admitted=a in map(anchor,admitted))
            heads.append(dict(action=a,**flags))
            reference_counts.update({k:int(v) for k,v in flags.items()})
        for stage,actual in (("current",final),("graph",admitted),("visible",proj["visible"][sid])):
            loose_counts[stage].update(loose(reference,actual))
            for k,counts in available_fields(reference,actual).items():
                questions[stage][k].update(counts)
        audit[sid] = dict(title=job["targets"][0]["title"],label=job["targets"][0]["label"],
                         source=dataset["sample_match"][sid],actions=heads,trace=details,
                         disposition=count_by_stage(details))
    all_links = [z for s in audit.values() for z in s["trace"]]
    stages = count_by_stage(all_links)
    lost = [z for z in all_links if z["stage"]=="dropped"]
    final_stats = report["stats"]["current"]
    require(stages["kept"]==report["stats"]["graph"]["relation"]["tp"] and
            stages["kept"]+stages["withheld"]==final_stats["relation"]["tp"] and
            sum(stages.values())==final_stats["relation"]["tp"]+final_stats["relation"]["fn"],"Lost a link")
    counts = Counter("absent_action" if not z["provided"] else "offered_pair" if z["offered"]
                     else "term_not_offered" for z in all_links)
    return dict(version="readiness-Q1",lock=report["lock"],corpus=dataset,graph=proj,
                role_selector_types=selectors,role_calls=len(replies),available=counts,overlap=loose_counts,
                action_funnel=dict(reference_counts),raw_model=dict(raw_counts),stages=stages,
                by_field={k:count_by_stage([x for x in all_links if x["field"]==k]) for k in FIELDS},
                selected_then_lost=dict(Counter(" / ".join(sorted({d["reason"] for d in x["decisions"]})) or "unmapped"
                                                for x in lost)),questions=questions,
                reference_unchanged=len(rows)*len(panel),cases=audit)


if __name__=="__main__":
    result=data()
    OUT.mkdir(exist_ok=True)
    ev.run.batch.write_json(FILE,result)
    for k in ("stages","action_funnel","raw_model","selected_then_lost"):
        print(k,result[k])
    print(result["graph"]["missing"])
    print(result["corpus"]["summary"])
