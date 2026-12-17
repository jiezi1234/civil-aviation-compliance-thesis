"""Evidence and review protection for pending extraction candidates. Offline, without model calls."""
from collections import Counter
from copy import deepcopy
import json
import re

import caac_prompt_pilot as p
import caac_technical as tech

OUT = p.DATA / "batch-dev-guard-v1"
# Only omission of a left parenthesis on a lettered reference, or the line wrap
# after 第 in a decimal reference, can be matched nonliterally.
REF = re.compile(r"(本条|第\s*\d+\.\d+)\(?(?=[a-z]\))")
WRAP = re.compile(r"第[ \t]*\r?\n[ \t]*(?=\d+\.\d+)")


def unique(text, term):
    return bool(term.strip()) and text.find(term) >= 0 and text.find(term) == text.rfind(term)


def ref_form(text):
    return REF.sub(r"\1", WRAP.sub("第",text))


def literal(term, text):
    """Match back to the exact source. Do not normalize decimals, negation or units."""
    if term in text or not term.strip():
        return term
    key = ref_form(term)
    if len(key) < 8 or not (REF.search(term) or WRAP.search(term)):
        return term
    pattern, offset = [], 0
    for m in re.finditer(r"(本条|第\d+\.\d+)(?=[a-z]\))", key):
        pattern.append(re.escape(key[offset:m.start()]))
        pattern.append(re.escape(m[0]).replace("第",r"第(?:[ \t]*\r?\n[ \t]*)?")+r"\(?")
        offset = m.end()
    pattern.append(re.escape(key[offset:]))
    matches = list(re.finditer("".join(pattern),text))
    if len(matches)==1 and ref_form(matches[0][0]) == key:
        return matches[0][0]
    return term


def extend(f, seg):
    """Require all missing text to form an adjacent prefix of this very clause."""
    q, text = f["quote"], seg["text"]
    missing = [(k,s) for k in p.LISTS for s in f[k] if s not in q]
    if not missing or not unique(text,q) or any(not unique(text,s) for _,s in missing):
        return None
    # Do not import a prior actor or transfer another action's deadline.
    fields = {k for k,_ in missing}
    sanction = (f["kind"]=="后果" and q.startswith("由") and "conditions" in fields and
                fields <= {"conditions","recipients"} and any("违反" in c for c in f["conditions"]))
    heading = (tech.technical(seg) and fields == {"conditions","qualifiers"} and
               all(k != "qualifiers" or s.startswith(("最大","最小")) for k,s in missing))
    if not (fields <= {"conditions","times"} or sanction or heading):
        return None
    stop = text.index(q)
    ranges = sorted((text.index(s),text.index(s)+len(s)) for _,s in missing)
    start = cut = ranges[0][0]
    if start >= stop or any(c in text[start:stop] for c in "。；！？\n"):
        return None
    for a,b in ranges:
        if b > stop or (a > cut and text[cut:a].strip(" ，,　") not in ("","并且","而","且")):
            return None
        cut = max(cut,b)
    if text[cut:stop].strip(" ，,　") not in ("","的","那么","则"):
        return None
    prefix = text[start:stop]
    if re.search(r"应当|必须|不得|另由|并由|改由",prefix):
        return None
    return prefix+q


def find_support(f,seg):
    """A positional intersection with the target is mandatory for every value."""
    text, q = seg["text"], f["quote"]
    if not unique(text,q):
        return None, ["unlocated_quote"]
    start = seg["start"] + text.index(q)
    where = dict(unit_id=seg["unit_id"],body_sha256=seg["body_sha256"],start=start,end=start+len(q))
    fields, errors = [], []
    for name in ("focus",*p.LISTS):
        terms = [f[name]] if name == "focus" else f[name]
        for i,term in enumerate(terms):
            if not term.strip() or term not in q:
                errors.append(f"{name}[{i}]")
                continue
            offsets = [[start+m.start(),start+m.start()+len(term)] for m in re.finditer(re.escape(term),q)]
            fields.append(dict(field=name,index=i,text=term,locations=offsets))
    return dict(span=where,fields=fields), errors


def paired_time(f,seg):
    """Keep an elliptical second deadline literal, and retain the shared anchor as a separate lead."""
    if len(f["times"]) != 2:
        return []
    first = re.fullmatch(r"([\u4e00-\u9fff]{1,14}后)[0-9]+小时内", f["times"][0])
    if not first:
        return []
    pattern = (r"(?P<anchor>"+re.escape(first[1])+r")(?P<first>[0-9]+小时内)"
               r"（(?P<c1>[^（）]+)）或者(?P<second>[0-9]+小时内)（(?P<c2>[^（）]+)）")
    pairs = list(re.finditer(pattern,f["quote"]))
    if len(pairs)!=1:
        return []
    m = pairs[0]
    if f["times"] != [m["anchor"]+m["first"],m["anchor"]+m["second"]]:
        return []
    if m["c1"]==m["c2"] or m["second"]==m["first"]:
        return []
    base = seg["text"].index(f["quote"])
    def source(name):
        return tech.span(seg,base+m.start(name),base+m.end(name))
    f["times"][1]=m["second"]
    # Keep the alternative qualifiers with their respective deadlines.
    f["exceptions"] = [s for s in f["exceptions"] if s not in (m["c1"],m["c2"])]
    return dict(anchor=source("anchor"),branches=[
        dict(duration=source("first"),condition=source("c1")),
        dict(duration=source("second"),condition=source("c2"))],review_status="pending")


def normalize(item,job):
    f = deepcopy(item)
    supplied = f.pop("source_span",None)
    p.Fact.model_validate(f)
    seg = p.targets(job).get(f["target"])
    out = dict(fact=f,changes=[],objects=[],errors=[],support=None,technical=False)
    if seg is None:
        out["errors"] = ["unknown_target"]
        return out
    text, q = seg["text"], f["quote"]
    if supplied and (supplied["unit_id"] != seg["unit_id"] or supplied["body_sha256"] != seg["body_sha256"]
                     or not seg["start"] <= supplied["start"] < supplied["end"] <= seg["end"]
                     or text[supplied["start"]-seg["start"]:supplied["end"]-seg["start"]] != q):
        out["errors"] = ["span_mismatch"]
        return out
    out["technical"] = tech.technical(seg) and f["kind"] not in ("版本","引用")
    if q not in text:
        alt = literal(q,text)
        # Other targets in a batch, neighbouring windows and cited clauses are read-only.
        foreign = [x["unit_id"] for x in job["context_only"]+job["targets"] if x is not seg
                   and q.strip() and literal(q,x["text"]) in x["text"]]
        if foreign:
            out.update(errors=["foreign_quote"],foreign_sources=foreign)
            return out
        if alt != q:
            f["quote"] = alt
            out["changes"].append("reference_layout")
    if not unique(text,f["quote"]):
        out["errors"] = ["unlocated_quote"]
        return out
    for k in p.LISTS:
        for i,t in enumerate(f[k]):
            new = literal(t,f["quote"])
            if new != t:
                f[k][i] = new
                out["changes"].append("restore_reference_"+k)
    long_quote = extend(f,seg)
    if long_quote:
        f["quote"] = long_quote
        out["changes"].append("adjacent_prefix")
    if unique(text,f["quote"]):
        pair = paired_time(f,seg)
        if pair:
            out["changes"].append("paired_time")
            out["time_pair"] = pair
    # A quoted communication channel is not an authority.
    for t in list(f["recipients"]):
        if (t.endswith(("信息系统","该系统","传真等方式")) and t.strip() and
                re.search(r"(?:通过|使用|向)[“「]?"+re.escape(t)+r"[”」]?(?:上报|报送|提交|补报)",f["quote"])):
            f["recipients"].remove(t)
            if t not in f["qualifiers"]:
                f["qualifiers"].append(t)
            out["changes"].append("channel")
    out["objects"] = tech.objects(seg,f)
    if out["objects"]:
        f["actors"] = [s for s in f["actors"] if s not in out["objects"]]
        out["changes"].append("component_not_actor")
    if out["technical"] and f["kind"]=="后果" and re.search("可以允许.*增加客座量",f["quote"]) and not re.search("处罚|罚款|违反",f["quote"]):
        f["kind"]="范围"
        out["changes"].append("technical_permission")
    out["support"],out["errors"] = find_support(f,seg)
    if out["support"]:
        f["source_span"]=out["support"]["span"]
    return out


def anchor(f):
    return f["target"], f["kind"], f["focus"]


def align(before,after):
    # Pair identical occurrence spans first. A repeated focus alone is not an identity.
    def identity(f):
        return anchor(f)+(f["quote"],)
    left,right = (Counter(map(identity,items)) for items in (before,after))
    pairs = {}
    for j,f in enumerate(after):
        if left[identity(f)] == right[identity(f)] == 1:
            pairs[j]=next(i for i,old in enumerate(before) if identity(old)==identity(f))
    l,r = (Counter(map(anchor,items)) for items in (before,after))
    for j,f in enumerate(after):
        if j in pairs or l[anchor(f)] != 1 or r[anchor(f)] != 1:
            continue
        i = next(i for i,old in enumerate(before) if anchor(old)==anchor(f))
        old = before[i]
        a,b = old.get("source_span"),f.get("source_span")
        if a and b and a["unit_id"]==b["unit_id"] and a["body_sha256"]==b["body_sha256"]:
            if (old["quote"] in f["quote"] or f["quote"] in old["quote"]) and (
                    max(a["start"],b["start"]) < min(a["end"],b["end"])):
                pairs[j]=i
    return pairs


def protect(prior, reviewed, job, others):
    """Restore only validated omissions. Keep the two versions and unresolved changes separate."""
    old, new = normalize(prior,job), normalize(reviewed,job)
    a,b = old["fact"],new["fact"]
    removed = {k:[t for t in a[k] if t not in b[k]] for k in p.LISTS}
    removed = {k:v for k,v in removed.items() if v}
    decision = dict(prior=prior,reviewed=reviewed,removed=removed,restored={},conflicts={})
    if not removed or any(err in new["errors"] for err in ("foreign_quote","span_mismatch","unknown_target","unlocated_quote")):
        return new,decision
    # An earlier object cannot be restored as an actor. The old wording is kept for audit.
    if old["errors"]:
        decision["conflicts"] = removed
        return new,decision
    seg = p.targets(job)[b["target"]]
    proposed = deepcopy(new)
    f = proposed["fact"]
    # Expansion is limited to an earlier literal, nested span around the same action.
    if b["quote"] in a["quote"] and not re.search(r"[。；！？\n]",a["quote"].rstrip("。；！？\n")):
        f["quote"] = a["quote"]
    for k,terms in removed.items():
        for t in terms:
            # A more specific retained term already contains the original words.
            if any(t in v for v in b[k]):
                continue
            # If the model moved this field to another action, do not copy it back.
            moved = any(x["target"]==f["target"] and x["focus"]!=f["focus"] and
                        ((x["quote"] in a["quote"] and t in x[k]) or
                         (k=="qualifiers" and x["focus"] in t and t in x["quote"])) for x in others)
            if moved or t not in f["quote"] or (b[k] and k in ("actors","times","recipients","conditions","exceptions")):
                decision["conflicts"].setdefault(k,[]).append(t)
                continue
            if k=="qualifiers" and t.endswith("信息系统") and "channel" in old["changes"]:
                # The review can introduce a misspelled channel, which has no span.
                if len(f["recipients"])==1 and f["recipients"][0] not in seg["text"] and f["recipients"][0].endswith("信息系统"):
                    f["recipients"]=[]
                    proposed["changes"].append("revert_unsubstantiated_channel")
            f[k].append(t)
            decision["restored"].setdefault(k,[]).append(t)
    if not decision["restored"]:
        return new,decision
    support, errors = find_support(f,seg)
    if errors or not support or tech.objects(seg,f):
        decision.update(restored={},conflicts=removed)
        return new,decision
    proposed.update(support=support,errors=[])
    f["source_span"]=support["span"]
    proposed["changes"].append("restore_verified_fields")
    return proposed,decision


def supplemental(f,seg):
    """Locate other mentions for inspection only. Never join non-contiguous text as a quote."""
    q, text = f["quote"], seg["text"]
    if not unique(text,q):
        return []
    start = text.index(q)
    lo = text.rfind("\n",0,start)+1
    hi = text.find("\n",start+len(q))
    if hi < 0:
        hi = len(text)
    results = []
    for field in p.LISTS:
        for i,value in enumerate(f[field]):
            if value in q or not value.strip():
                continue
            candidates = []
            for m in re.finditer(re.escape(value),text):
                same_line = lo <= m.start() < m.end() <= hi
                candidates.append(dict(span=tech.span(seg,m.start(),m.end()),same_line=same_line))
            results.append(dict(field=field,index=i,text=value,candidates=candidates))
    if f["kind"]=="后果" and f["focus"]=="处以罚款" and f["focus"] not in q:
        pattern = r"处以(?P<amount>[0-9０-９一二三四五六七八九十百千万亿零点. ]+元以上[0-9０-９一二三四五六七八九十百千万亿零点. ]+元以下)罚款"
        m = re.search(pattern,q)
        if m:
            results.append(dict(field="focus",index=0,text=f["focus"],candidates=[
                dict(span=tech.span(seg,start+m.start(),start+m.end()),same_line=True,
                     amount=tech.span(seg,start+m.start("amount"),start+m.end("amount")))]))
    return results


def guard(job,record):
    if record["state"]!="success":
        return [],[dict(job_id=job["job_id"],reason="incomplete",state=record["state"])]
    if record["job_id"] != job["job_id"] or record["checked"] != p.audit_final(job,record):
        raise ValueError("Checked facts changed since extraction")
    final = record["checked"]["items"]
    turns = record["rounds"]
    previous = turns[-2] if turns[-1]["step"]=="review" and len(turns)>1 else None
    prior = previous["items"] if previous and previous["step"]!="split" else []
    pairs = align(prior,final)
    unmatched = [dict(job_id=job["job_id"],sample_id=record["sample_id"],reason="unpaired_prior",
                       prior_index=i,fact=old,review_status="pending") for i,old in enumerate(prior)
                 if i not in pairs.values()]
    if previous and previous["step"]=="split":
        # Anchor-only output has no business fields to merge. Preserve steps which
        # disappeared or changed identity for a separate inspection.
        matches = align(previous["items"],final)
        unmatched.extend(dict(job_id=job["job_id"],sample_id=record["sample_id"],reason="unpaired_anchor",
                              prior_index=i,fact=old,review_status="pending")
                         for i,old in enumerate(previous["items"]) if i not in matches.values())
    results = []
    for i,item in enumerate(final):
        decision = None
        if i in pairs:
            j = pairs[i]
            out,decision = protect(prior[j],item,job,final[:i]+final[i+1:])
            decision["prior_index"]=j
        else:
            out = normalize(item,job)
        f = out["fact"]
        if out["support"]:
            base = out["support"]["span"]["start"]
            out["support"]["objects"] = [
                dict(text=t,locations=[[base+m.start(),base+m.end()] for m in re.finditer(re.escape(t),f["quote"])])
                for t in out["objects"]]
        warnings = []
        source_issues = [issue for issue in record["checked"]["issues"]
                         if issue.startswith(f"{i}:") or not issue.partition(":")[0].isdigit()]
        if source_issues:
            warnings.append("original_check")
        if out["changes"]:
            warnings.append("changed_candidate")
        if unmatched:
            warnings.append("prior_fact_unpaired")
        if out["errors"] and any(err.split("[")[0] in p.LISTS for err in out["errors"]):
            out["foreign_fields"] = [
                dict(field=k,index=n,unit_id=ctx["unit_id"])
                for k in p.LISTS for n,t in enumerate(f[k]) for ctx in job["context_only"]
                if t.strip() and t in ctx["text"] and t not in p.targets(job)[f["target"]]["text"]]
        if decision and decision["conflicts"]:
            warnings.append("review_conflict")
        if prior and i not in pairs and any(anchor(x)==anchor(item) for x in prior):
            warnings.append("ambiguous_review")
        if f["kind"] in ("要求","后果") and not f["actors"] and not out["technical"]:
            warnings.append("actor_unresolved")
        if f["uncertain"]:
            warnings.append("model_uncertain")
        if out["technical"]:
            warnings.append("technical_scope_check")
        if out["errors"]:
            route = "quarantine" if "foreign_quote" in out["errors"] or out.get("foreign_fields") else "evidence_hold"
        elif warnings:
            route = "review"
        else:
            route = "candidate"
        if route=="evidence_hold" and out["support"]:
            out["leads"] = supplemental(f,p.targets(job)[f["target"]])
        results.append(dict(job_id=job["job_id"],sample_id=record["sample_id"],index=i,
                            original=item,source_issues=source_issues,review_status="pending",route=route,flags=warnings,
                            review=decision,**out))
    return results,unmatched


def build(plan,records):
    jobs = {j["job_id"]:(j,s) for j,s in plan}
    rows,unpaired,numbers = [],[],[]
    seen = set()
    for record in records:
        key = record["job_id"]
        job,sample = jobs[key]
        if key in seen or sample!=record["sample_id"]:
            raise ValueError("Wrong task or duplicate")
        seen.add(key)
        items,remaining=guard(job,record)
        rows.extend(items)
        unpaired.extend(remaining)
        for seg in job["targets"]:
            for observation in tech.constraints(seg):
                numbers.append(dict(job_id=key,sample_id=sample,**observation))
    return rows,unpaired,numbers


def summarize(rows,unpaired,numbers):
    decisions = [x["review"] for x in rows if x["review"]]
    return dict(facts=len(rows),routes=dict(Counter(x["route"] for x in rows)),
                located=sum(not x["errors"] for x in rows),
                corrections=dict(Counter(k for x in rows for k in x["changes"])),
                comparisons=len(decisions),pending_prior=dict(Counter(x["reason"] for x in unpaired)),
                restored_facts=sum(bool(d["restored"]) for d in decisions),
                conflicts=sum(bool(d["conflicts"]) for d in decisions),
                technical_objects=sum(len(x["objects"]) for x in rows),
                observations=dict(Counter(x["kind"] for x in numbers)))


def leads_page(rows):
    names = dict(focus="动作",actors="主体",recipients="接收方或对象",materials="材料",conditions="条件",
                 exceptions="例外",times="时间",qualifiers="限定")
    lines = ["# 同条证据核对单","","只列当前目标段中能逐字找到的线索。位置按条文正文从零起算，右端不含。",
             "同一词出现多次时全部列出。是否修饰当前动作须结合条文判断。所有条目保持待核。",
             "","[查看原事实及全部坐标](./证据不足.jsonl)　[跨条错引单列](./错引隔离.jsonl)",""]
    for r in rows:
        if not r.get("leads"):
            continue
        f=r["fact"]
        lines.extend([f'## {r["sample_id"]} · {r["job_id"]} · 序号 {r["index"]}　{f["focus"]}',"",
                      "> "+f["quote"].replace("\n","\n> "),""])
        for lead in r["leads"]:
            lines.append(f'**{names[lead["field"]]}**　{lead["text"]}')
            for loc in lead["candidates"]:
                t=loc["span"]
                suffix="同一行" if loc["same_line"] else "其他行"
                lines.append(f'- [{t["start"]}, {t["end"]})　{t["quote"]}　（{suffix}）')
            if not lead["candidates"]:
                lines.append("- 目标段没有对应的连续文字。")
            lines.append("")
    return "\n".join(lines)


def save(plan,records,destination=OUT):
    rows,unpaired,numbers = build(plan,records)
    stats=summarize(rows,unpaired,numbers)
    destination.mkdir(parents=True,exist_ok=True)
    def write(name,text):
        path=destination/name
        tmp=path.with_suffix(".tmp")
        tmp.write_bytes(text.encode())
        tmp.replace(path)
    for name,items in [("逐项对照",rows),("待核的原轮次事实",unpaired),("技术数值与范围",numbers),
                       ("已定位候选",[x for x in rows if not x["errors"]]),
                       ("证据不足",[x for x in rows if x["errors"]]),
                       ("错引隔离",[x for x in rows if x["route"]=="quarantine"]),
                       ("复核字段变动",[x for x in rows if x["review"] and x["review"]["removed"]])]:
        write(name+".jsonl","".join(json.dumps(x,ensure_ascii=False,sort_keys=True)+"\n" for x in items))
    write("同条证据核对单.md",leads_page(rows))
    write("复验统计.json",json.dumps(stats,ensure_ascii=False,indent=2,sort_keys=True)+"\n")
    # Keep the single-quote audit intact and export contextual evidence independently.
    import caac_evidence_links as evidence
    evidence.save(plan,rows,evidence.OUT if destination==OUT else destination/"context")
    return stats


if __name__ == "__main__":
    import caac_batch as batch
    import caac_batch_audit as audit
    audit.audit()
    print(save(batch.load_plan(),audit.read("任务记录.json")))
