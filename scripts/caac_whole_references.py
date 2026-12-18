"""Resolve explicit same-carrier references for off-prompt inspection only.

Keep the entire referenced article, plus exact item coordinates when its numbering is unambiguous.
Do not follow a second hop or import any duty, actor, date or legal status. No network or model.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from contextlib import closing
from copy import deepcopy
import re
import unicodedata

from caac_whole_tasks import ctx, sg, ensure, ROOT

REPORT=ROOT/"同载体引条补查.json"
INDEX=ctx.DOC/"38-同载体引条回查.md"
NEXT=re.compile(r"\s*(以及|或者|、|和|或|及|至|到)\s*(第[一二三四五六七八九十百千〇零两0-9０-９.．]+条)")
PREFIX=re.compile(r"\s*(以及|或者|、|和|或|及|至|到)?\s*(?:第\s*)?"
                  r"(?:[(（]([a-zA-Zａ-ｚＡ-Ｚ0-9０-９一二三四五六七八九十]+)[)）]|([一二三四五六七八九十0-9０-９]+))\s*([款项])")
MARKER=re.compile(r"[(（]([a-zａ-ｚA-ZＡ-Ｚ]|[0-9０-９]{1,3}|[一二三四五六七八九十]{1,3})[)）](?!\s*[款项])")
RANGE={"至","到"}


def norm(s):
    return unicodedata.normalize("NFKC",s)


def style(value):
    s=norm(value)
    return "digits" if s.isdecimal() else "alpha" if re.fullmatch("[A-Za-z]",s) else "han"


def index(value):
    s=norm(value)
    if style(s)=="alpha":
        return ord(s.lower())-96
    return ctx.number("第"+s+"条")


def principal(t):
    """Include only consecutive article references. External titles end the current list."""
    for m in sg.CITE.finditer(t):
        first=ctx.span(t,m)
        yield dict(group=first,ref=first,label=m[1],connector=None)
        pos=m.end()
        while q:=NEXT.match(t,pos):
            yield dict(group=first,ref=ctx.span(t,q,2),label=q[2],connector=ctx.span(t,q,1))
            pos=q.end()


def selectors(t,start):
    """A sequence such as (a)款(6)项、(7)项 retains its parent; a fresh 款 starts another."""
    parts=[]
    while m:=PREFIX.match(t,start):
        connector,a,b,unit=m.groups()
        value=norm(a or b)
        if b and "第" not in m[0]:
            break
        if parts and connector is None and not (parts[-1]["kind"]=="款" and unit=="项"):
            break
        if not parts and connector:
            break
        if parts and connector and parts[-1]["kind"]!=unit:
            break
        if unit=="项" and style(value)=="alpha":
            break
        i=m.start() if not connector else m.end(1)
        part=dict(trigger=sg.span(t,i,m.end(),t[i:m.end()]),value=value,kind=unit,
                  connector=ctx.span(t,m,1) if connector else None)
        parts.append(part)
        start=m.end()
    return parts


def series(t,a,b,value):
    """A strict, contiguous marker sequence starting at one. Never pick among duplicates."""
    seq=[]
    family=style(value)
    first_case=norm(value).islower()
    for m in MARKER.finditer(t,a,b):
        v=norm(m[1])
        if style(v)!=family:
            continue
        if family=="alpha":
            # A lower Roman child after a colon/semicolon is not a new top-level (i), (v), (x).
            if v.islower()!=first_case:
                return {}
            if m.start()>a and t[m.start()-1] in ":：;；" and v.lower() in {"i","v","x"}:
                if index(v)==len(seq)+1:
                    return {}
                continue
        n=index(v)
        if n!=len(seq)+1:
            return {}
        if seq and m.start()>a and t[m.start()-1] not in ".。；;:：\n\r \t　":
            return {}
        seq.append(m.start())
    if len(seq)<2:
        return {}
    end=seq[1:]+[b]
    return {i+1:sg.span(t,p,q,t[p:q]) for i,(p,q) in enumerate(zip(seq,end,strict=True))}


def locate(t,parts):
    """Resolve marker suffixes conservatively and keep the introductory paragraph."""
    results=[]
    parent=None
    prev=None
    for p in parts:
        if p["kind"]=="款":
            parent=None
        a,b=parent[:2] if parent else (0,len(t))
        seq={}
        if not (p["kind"]=="项" and parent is None and any(v["kind"]=="款" for v in parts)):
            # A bare 第N款 can denote an unnumbered paragraph. Do not equate it to item (N).
            nested_numbers=(p["kind"]=="项" and parent is None and
                            any(style(m[1])=="alpha" for m in MARKER.finditer(t)))
            if not nested_numbers and (p["kind"]=="项" or style(p["value"])=="alpha"):
                seq=series(t,a,b,p["value"])
        number=index(p["value"])
        loc=seq.get(number)
        is_range=p["connector"] and p["connector"][2] in RANGE
        between=[]
        status="located" if loc else "unresolved"
        if is_range:
            if not (loc and prev and prev["location"] and prev["kind"]==p["kind"] and
                    style(prev["value"])==style(p["value"]) and prev["parent"]==parent and
                    index(prev["value"])<number):
                status="ambiguous_range"
            else:
                between=[seq[j] for j in range(index(prev["value"])+1,number)]
        lead=None
        if loc and seq[1][0]>a and t[a:seq[1][0]].strip():
            lead=sg.span(t,a,seq[1][0],t[a:seq[1][0]])
        result=dict(p,location=loc,parent=parent,lead=lead,between=between,status=status)
        results.append(result)
        if p["kind"]=="款":
            parent=loc
        prev=result
    return results


def endpoint_map(rows):
    lookup=defaultdict(list)
    for row in rows.values():
        lookup[norm(row["label"])].append(row)
    return lookup


def target(lookup,name,source):
    hits=lookup.get(norm(name),[])
    if len(hits)!=1:
        return None,"ambiguous" if hits else "not_in_carrier"
    x,=hits
    if x["unit_id"]==source["unit_id"]:
        return None,"self"
    ensure(all(x[k]==source[k] for k in ("doc_version_id","source_id","file_sha256")),"Version mismatch")
    ensure(sg.digest(x["body_text"])==x["body_sha256"],"Changed reference text")
    return x,"linked"


def article_range(lookup,source,left,right):
    """Require the catalogue itself to prove every intervening step in a simple range."""
    if not left or not right:
        return None
    first,last=ctx.number(left["label"]),ctx.number(right["label"])
    if not first or not last or not first<last or last-first>len(lookup):
        return None
    rowset=defaultdict(list)
    for items in lookup.values():
        for row in items:
            n=ctx.number(row["label"])
            if n and first<=n<=last:
                rowset[n].append(row)
    if any(len(rowset[i])!=1 for i in range(first,last+1)):
        return None
    seq=[rowset[i][0] for i in range(first,last+1)]
    if not left["heading_path"] or left["heading_path"]=="[]":
        return None
    if any(not all(x[k]==source[k] for k in ("doc_version_id","source_id","file_sha256")) or
           x["unit_id"]==source["unit_id"] or sg.digest(x["body_text"])!=x["body_sha256"] for x in seq):
        return None
    if any(not ctx.previous(y,x) for x,y in zip(seq,seq[1:])):
        return None
    return seq[1:-1]


def resolve(row,lookup):
    t=row["body_text"]
    ensure(sg.digest(t)==row["body_sha256"],"Changed source text")
    links=[]
    refs={}
    previous=None
    for part in principal(t):
        to,state=target(lookup,part["label"],row)
        implied=[]
        via=part["connector"]
        status=None
        if via and via[2] in RANGE:
            mids=article_range(lookup,row,previous,to)
            status="range_unresolved" if mids is None else "continuous"
            for x in mids or ():
                refs[x["unit_id"]]=sg.cite(x)
                implied.append(x["unit_id"])
        previous=to
        suffix=selectors(t,part["ref"][1])
        if to:
            refs[to["unit_id"]]=sg.cite(to)
        evidence=locate(to["body_text"],suffix) if to else [dict(p,status="unresolved") for p in suffix]
        links.append(dict(part,unit=to["unit_id"] if to else None,state=state,middle=implied,
                          range_status=status,qualifiers=evidence))
    return dict(origin=sg.cite(row),links=links,references=refs,authority="lookup_only",issued=0)


def carrier(db,ver):
    rows={q["unit_id"]:dict(q) for q in db.execute(
        "SELECT * FROM evidence WHERE doc_version_id=? ORDER BY unit_id",(ver,))}
    ensure(rows,"Missing carrier")
    first=next(iter(rows.values()))
    sg.verify_file(first)
    ensure(all(all(r[k]==first[k] for k in ("file_sha256","source_id","doc_version_id","path")) and
               r["body_sha256"]==sg.digest(r["body_text"]) for r in rows.values()),"Carrier changed")
    return rows


def get(db,row):
    rows=carrier(db,row["doc_version_id"])
    ensure(rows.get(row["unit_id"])==row,"Unknown origin")
    return resolve(row,endpoint_map(rows))


def regions(k):
    """A specific item narrows the evidence area. Do not admit its entire parent or siblings."""
    parts=k["qualifiers"]
    result=[]
    for i,p in enumerate(parts):
        if p["status"]!="located":
            return []
        leaf=not (p["kind"]=="款" and i+1<len(parts) and parts[i+1]["kind"]=="项")
        if leaf:
            result.extend([p["location"],*p["between"]])
    return sorted(result)


def admits(areas,key,span,trigger=None):
    """Without a trigger, every applicable restriction must hold. Never infer one by order."""
    rules=areas.get(key,[])
    if not rules:
        return True
    relevant=[r for r in rules if r["trigger"]==trigger] or rules
    return all(any(p[0]<=span[0] and span[1]<=p[1] for p in r["regions"]) for r in relevant)


def filter_evidence(case,decoded):
    areas=case.get("reference_regions",{})
    if not areas:
        return
    for rule in decoded["rules"]:
        kept=[]
        for a,key,b in rule["ref"]:
            if admits(areas,key,b,a):
                kept.append([a,key,b])
            else:
                rule["issues"].append(dict(field="ref",code="outside_cited_item",raw=[a,key,b]))
        rule["ref"]=kept


def check_votes(case,votes):
    areas=case.get("reference_regions",{})
    if not areas:
        return
    for vote in votes.values():
        if any(not admits(areas,e["source"],e["span"]) for e in vote["evidence"]):
            vote["usable"]=False
            vote["errors"].append("outside_cited_item")


def restrict(packet,out):
    """Hold an ambiguous article/item even if another alias or sibling happens to fetch it."""
    ensure(out["origin"]==packet["T"] and out["authority"]=="lookup_only" and out["issued"]==0,
           "Different reference owner")
    c=deepcopy(packet)
    issues=[]
    masked=set()
    for k in out["links"]:
        reasons=[]
        if k["state"]!="linked":
            reasons.append("target_"+k["state"])
        if k["range_status"]=="range_unresolved":
            reasons.append("range_unresolved")
        if any(q["status"]!="located" for q in k["qualifiers"]):
            reasons.append("unresolved_selector")
        if reasons:
            masked.add(tuple(k["group"]))
            issues.append(dict(span=k["ref"],reasons=reasons,
                               selectors=[q["trigger"] for q in k["qualifiers"] if q["status"]!="located"]))
    units={k["unit"] for k in out["links"] if tuple(k["group"]) in masked}
    removed={key for key,v in c["context"].items() if v["unit_id"] in units}
    removed.update(k["ref"] for k in c["links"] if k["ref"] and tuple(k["trigger"]) in masked)
    for link in c["links"]:
        if link["ref"] in removed or tuple(link["trigger"]) in masked:
            link.update(ref=None,evidence=None,status="unresolved_selector_or_target",authority="lead_only")
    for key in removed:
        del c["context"][key]
    limited={}
    for key,v in c["context"].items():
        for k in out["links"]:
            if k["unit"]==v["unit_id"] and k["qualifiers"]:
                limited.setdefault(key,[]).append(dict(trigger=k["ref"],regions=regions(k)))
    c["reference_regions"]=limited
    c["reference_holds"]=issues
    # Full lookup evidence is available outside of the model input. ctx.material has a whitelist.
    c["reference_lookup"]=out
    return c


def build():
    import caac_whole_graph as graph
    versions={f["source"]["doc_version_id"]:s for s,f in graph.load()["cases"].items()}
    ensure(len(versions)==44,"Unexpected validation set")
    counts=Counter()
    cases={}
    refs={}
    with closing(sg.readonly()) as db:
        ensure(sg.logical_sha(db)==ctx.gate.SOURCE_SHA,"Unexpected evidence graph")
        for ver,sid in sorted(versions.items()):
            rows=carrier(db,ver)
            counts["clauses"]+=len(rows)
            counts["carriers"]+=1
            counts["with_cites"]+=any(sg.CITE.search(x["body_text"]) for x in rows.values())
            lookup=endpoint_map(rows)
            for uid,row in rows.items():
                if not sg.CITE.search(row["body_text"]):
                    continue
                out=resolve(row,lookup)
                packet=ctx.case(db,row)
                old={tuple(k["trigger"]):k for k in packet["links"] if k["kind"]=="citation"}
                ledger={tuple(x[:3]):x[3] for x in db.execute(
                    "SELECT start,stop,quote,target FROM citation_hint WHERE origin=?",(uid,))}
                initial={tuple(x["ref"]):x["unit"] for x in out["links"] if not x["connector"]}
                ensure(len(old)==len(initial) and ledger==initial,"Source index disagrees")
                counts["origins"]+=1
                for k in out["links"]:
                    v=old.get(tuple(k["ref"]))
                    if v:
                        counts["old_total"]+=1
                        tag="in_packet" if v["ref"] else v["status"]
                        if v["ref"]:
                            ensure(packet["context"][v["ref"]]["unit_id"]==k["unit"],"Changed context")
                        if tag=="outside_window":
                            counts["long" if len(out["references"][k["unit"]]["span"][2])>ctx.MAX_CHARS
                                   else "shared_limit"]+=1
                    else:
                        tag="continuation"
                    k["old"]=tag
                    counts[tag]+=1
                    counts[k["state"]]+=1
                    if k["range_status"]:
                        counts[k["range_status"]]+=1
                    counts["middle"]+=len(k["middle"])
                    for r in k["qualifiers"]:
                        counts["qualifiers"]+=1
                        counts["part_"+r["status"]]+=1
                        counts["part_middle"]+=len(r.get("between",[]))
                refs.update(out.pop("references"))
                cases[uid]=dict(out,group=sid)
    counts["distinct_targets"]=len(refs)
    return dict(cases=cases,references=refs,counts=dict(counts),source=ctx.gate.SOURCE_SHA,
                authority="lookup_only",issued=0,model_calls=0)


def markdown(doc):
    c=doc["counts"]
    lines=["# 同载体引条回查","",
           "范围限于第 38 至 40 篇已经抽到的 44 份文件。下表按载体分组，列出这些文件内出现明确本文件引条的条文。组名对应原样本所在文件。每一行可以来自该文件的其他条文。","",
           f'检查 {c["clauses"]:,} 条底稿，涉及 {c["origins"]} 个引用来源。原窗口有 {c["outside_window"]} 处明确引用未装入。'
           "这是按冻结规则重建输入窗口的结果，扩展检查没有请求模型。“补查”表示超出原窗口，“续列”表示沿用前面的本文件指称。范围中间条和款项定位均只作阅读线索。"
           "同一目标可以被反复引用，不据此推断适用、现行有效或承担责任。","",
           "[返回上下文说明](../38-上下文补全与跨条证据.md)　·　[完整文本、位置及载体摘要](../../../../data/caac/whole-rules-v1/同载体引条补查.json)","",
           "从项目根目录运行 `.venv/bin/python -B scripts/caac_whole_references.py --unit '完整条文编号'` 可单独查看两端原文。"
           "位置从 0 开始，右端不含。","","## 一处不能自动挂接的款项","",
           "下面是 Q03 所在载体的另一条原文，属于扩展核查。第 88 页开始第 92.685 条，第 89 页的 (e) 款指向第 92.51 条 (b) 款第 (4) 项。"
           "同一 PDF 第 4 至 5 页的 (b) 款从 (1) 到 (3)，随后转入 (c) 款。第 4 页的 (4) 属于 (a) 款。第 6 页接续 (e)、(f) 款并进入第 92.53 条。","",
           "本地原页和现有切分在这里一致。保留引条本身，目标项位置留空。不能借用 (a) 款的第 (4) 项，"
           "也不据此猜测引用人原意、认定错误版本或判断现行效力。","",
           "[归档原始 PDF](../../../../data/caac/2026-12-15/raw/caac-mhgz-20240103_222566/001.pdf)　·　"
           "[原页渲染脚本](../图源/38-02-引条原页渲染.py)","",
           "| 引用方起始页 | 引用所在页 |","|---|---|",
           "| ![第 88 页，第 92.685 条起始位置](../图片/38-02-引条原页-088.png) | ![第 89 页，引用 (b) 款第 (4) 项](../图片/38-02-引条原页-089.png) |","",
           "| 目标条起始页 | (b) 款转入 (c) 款 | 目标条结束页 |","|---|---|---|",
           "| ![第 4 页，上款另有第 (4) 项](../图片/38-02-引条原页-004.png) | ![第 5 页，(b) 款止于 (3)](../图片/38-02-引条原页-005.png) | ![第 6 页，后续条号](../图片/38-02-引条原页-006.png) |"]
    last=None
    for uid,item in sorted(doc["cases"].items(),key=lambda p:(p[1]["group"],p[0])):
        src=item["origin"]
        s=item["group"]
        if last!=s:
            lines.extend(["","## "+s+"　"+src["title"].replace("\n"," "),""])
            last=s
        lines.extend(["","### "+src["label"]+(f'　底稿第 {src["page_start"]} 页' if src["page_start"] else ""),
                      "","`"+uid+"`","","| 起点 | 原文触发词 | 原窗口 | 被引位置与附加范围 |",
                      "|---:|---|---|---|"])
        for k in item["links"]:
            target=doc["references"].get(k["unit"])
            loc=target["label"] if target else "待核"
            if target and target["page_start"]:
                loc+="，第 "+str(target["page_start"])+" 页"
            if k["middle"]:
                loc+="，中间条 "+"、".join(doc["references"][u]["label"] for u in k["middle"])
            elif k["range_status"]=="range_unresolved":
                loc+="，范围待核"
            for m in k["qualifiers"]:
                loc+="，"+m["trigger"][2].strip()
                if m["status"]=="located":
                    loc+=f' [{m["location"][0]}, {m["location"][1]})'
                    if m["between"]:
                        loc+="，中间另 "+str(len(m["between"]))+" 项"
                else:
                    loc+=" 待核"
            trigger=((k["connector"] or [0,0,""])[2]+k["ref"][2]).replace("\n"," ")
            label={"outside_window":"补查","continuation":"续列","in_packet":"已附"}.get(k["old"],"待核")
            lines.append(f'| {k["ref"][0]} | {trigger} | {label} | {loc} |')
    return "\n".join(lines)+"\n"


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--unit")
    args=p.parse_args()
    if args.unit:
        with closing(sg.readonly()) as db:
            ensure(sg.logical_sha(db)==ctx.gate.SOURCE_SHA,"Unexpected evidence graph")
            print(sg.pack(get(db,sg.get_clause(db,args.unit))))
        return
    doc=build()
    sg.save(REPORT,doc)
    from caac_whole_reader import put
    put(INDEX,markdown(doc))
    print(doc["counts"])


if __name__=="__main__":
    main()
