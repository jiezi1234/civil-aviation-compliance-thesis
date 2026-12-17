"""Reproduce v10, replay v11 and compare the same three reference sets offline."""
from collections import Counter
from copy import deepcopy

import caac_local_evidence as engine
import caac_main_eval as previous
import caac_role_run as rr

p,score,require=previous.p,previous.score,previous.require
read=previous.old.prev.read
OUT=p.DATA/engine.VERSION
SHEET=p.KG/"26-原文证据与局部异常逐项核对.md"


def sources(name):
    if name=="H":
        return rr.prior.OUT/"关联结果.json",rr.prior.OUT/"抽取记录.json",rr.OUT/"模型记录.json",rr.DB
    out=previous.third.v.OUT if name=="N" else previous.v.OUT
    return out/"动作证据.json",out/"动作记录.json",out/"角色记录.json",out/"roles.sqlite3"


def anchored(plan,data):
    """A matching field alone need not imply a verified action selector."""
    targets={sid:rr.p.targets(job) for job,sid in plan}
    idx=engine.ma.ev.Index(engine.al.source_rows(plan))
    kept=[]
    for f in data["facts"]:
        if not f.get("action"):
            continue
        seg=targets[f["sample_id"]][f["target"]]
        idx.bind(seg)
        focus=engine.head(f)
        key=engine.roles.checked_span(idx,seg,focus)
        support=f["field_support"]["focus[0]"]
        require(f["unit_id"]==seg["unit_id"] and f["doc_version_id"]==seg["doc_version_id"]
                and f["fact"]["focus"]==focus["text"] and key in f["support_roles"]["action"]
                and key in f["evidence_ids"] and idx.spans[key]==data["spans"][key]
                and support["mode"]=="literal" and support["locations"]==[list(engine.span(focus))],
                "Unverified action focus")
        kept.append(f)
    return dict(data,facts=kept)


def verify(plan,data,graph):
    previous.verify(data,graph)
    idx=engine.ma.ev.Index(engine.al.source_rows(plan))
    spans=data["spans"]
    nodes=graph["action_nodes"]
    facts={f["fact_id"]:f for f in data["facts"]}
    archived={v["fact"]["fact_id"]:v["fact"] for v in data["structural_context"]}
    targets={sid:rr.p.targets(job) for job,sid in plan}
    roles={d["role_id"]:d for d in data["role_decisions"]}
    for f in facts.values():
        if f.get("action") and f["status"]=="hold":
            require(engine.aid(f) not in nodes,"Held action admitted")
    for a in data["location_audit"]:
        key=a["fact_id"]
        if a["state"]=="held":
            require(key in facts and not facts[key].get("action"),"Changed held action")
            continue
        f=(facts|archived)[key]
        seg=targets[a["sample_id"]][a["target"]]
        idx.bind(seg)
        ids=a["fragments"]
        frames=engine.loc.split_quote(seg,a["original_quote"],list(engine.loc.frames(seg)))
        require(len(frames)==1 and a["original_quote"]==a["prior"]["quote"],"Lost discontinuous quote")
        expected=dict(frames[0],focus=engine.head(f))
        for name in ("header","number","primary","focus"):
            sid=idx.add(seg,engine.span(expected[name]))
            require(sid==ids[name] and sid in f["evidence_ids"] and idx.spans[sid]==spans[sid],"Fragment drift")
        proof=f["fact"]["source_span"]
        require(f["fact"]["quote"]==spans[ids["primary"]]["quote"] and
                engine.span(proof)==engine.span(expected["primary"]) and proof["body_sha256"]==seg["body_sha256"]
                and proof["unit_id"]==seg["unit_id"] and engine.aid(f) not in nodes,"Unreviewed recovery")
        if a["state"]=="embedded":
            parent=facts[a["parent_fact_id"]]
            require(key in archived and parent["unit_id"]==f["unit_id"] and
                    engine.ma.inside(parent["action"]["command_content"],engine.head(f)),"Detached command content")
    for a in data["cleared_selectors"]:
        for proof in a["proofs"]:
            child=(facts|archived)[proof["fact_id"]]
            require(proof["focus_id"] in child["evidence_ids"] and
                    child["unit_id"]==facts[a["fact_id"]]["unit_id"],"Unverified selector release")
    for sid,audit in data["link_audit"].items():
        if audit["state"]!="partial":
            require(not any(f.get("action") and engine.aid(f) in nodes for f in facts.values()
                            if f["sample_id"]==sid),"Blocked reply admitted")
            continue
        slots=audit["slots"]
        for item in audit["entries"]:
            if item["status"]!="eligible":
                require(not item.get("role_ids"),"Rejected edge reused")
                continue
            for rid in item.get("role_ids",[]):
                d=roles[rid]
                require(d["action_id"]==slots[str(item["slot"])]["action_id"] and d["role"]==item["role"]
                        and d["status"]=="applies" and engine.span(d)==engine.span(item["edge"]),"Moved edge")
        for outcome in audit["outcomes"]:
            h=slots[str(outcome["slot"])]
            f=facts[outcome["fact_id"]]
            require(h["action_id"]==engine.aid(f) and engine.span(h)==engine.span(engine.head(f)),"Reindexed slot")
            seg=targets[sid][h["target"]]
            idx.bind(seg)
            if h["action_id"] in nodes:
                require(outcome["supports"] and not f["remaining"],"Unsupported partial action")
            for support in outcome["supports"]:
                d=roles[support["role_id"]]
                key=idx.add(seg,engine.span(d))
                require(d["action_id"]==h["action_id"] and key==support["evidence_id"] and
                        idx.spans[key]==spans[key] and spans[key]["quote"]==d["text"],"Unsupported role")


def evaluate(name):
    plan,_,_,labs,hashes=previous.load(name)
    raw,acts,roles,db=sources(name)
    base,ar,rrs=map(read,(raw,acts,roles))
    old_file=previous.OUT/(name+"-结构证据.json")
    old_graph=previous.OUT/(name+"-候选子图.json")
    before,g0=read(old_file),read(old_graph)
    old=previous.engine.build(plan,base,rrs)
    if "reviewed" in before:
        old["reviewed"]=[r["sample_id"] for r in ar if any(x["step"]=="review" for x in r["rounds"])]
    require(old==before and previous.engine.preview(plan,old)==g0,"Failed to reproduce prior evidence")
    files=(raw,acts,roles,db,old_file,old_graph)
    hashes.update({f.relative_to(p.ROOT).as_posix():p.sha(f.read_bytes()) for f in files})
    snapshot=deepcopy((base,ar,rrs))
    result=engine.build(plan,base,ar,rrs,db)
    require(snapshot==(base,ar,rrs),"Changed inputs")
    preview=engine.preview(plan,result)
    verify(plan,result,preview)
    rows,stats,checks={},{},{}
    for key,bundle,g in (("before",before,g0),("after",result,preview)):
        for prefix,subset in (("",bundle),("anchored_",anchored(plan,bundle)),("admitted_",previous.admitted(bundle,g))):
            stage=prefix+key
            rows[stage]=score.evaluate(labs,subset)
            stats[stage]=score.summary(rows[stage])
            if name=="N":
                allowed={engine.aid(f) for f in subset["facts"] if f.get("action")} if prefix else None
                checks[stage]=previous.third.probes(labs,rows[stage],bundle,allowed)
        stats[key+"_nodes"]=len(g["action_nodes"])
    baseline=read(previous.OUT/"回归统计.json")[name]
    for prefix in ("","admitted_"):
        require(stats[prefix+"before"]==baseline[prefix+"after"],"Baseline drift")
        if name=="N":
            require(checks[prefix+"before"]==baseline["probes"][prefix+"after"],"Probe drift")
        for field in ("action","relation","complete"):
            require(len({stats[k][field]["tp"]+stats[k][field]["fn"] for k in rows})==1,"Denominator drift")
    audits=result["link_audit"].values()
    stats.update(probes=checks,samples=len(plan),hashes=hashes,
        role_delta=previous.old.prev.changes(rows["before"],rows["after"]),
        anchored_delta=previous.old.prev.changes(rows["anchored_before"],rows["anchored_after"]),
        admitted_delta=previous.old.prev.changes(rows["admitted_before"],rows["admitted_after"]),
        locations=dict(Counter(d["state"] for d in result["location_audit"])),
        links=dict(Counter(d["status"] for a in audits for d in a["entries"])),
        sources=dict(Counter(x["reason"] for a in audits for item in a.get("outcomes",[]) for x in item["supports"])),
        changed_samples=[x["sample_id"] for x,y in zip(rows["before"],rows["after"],strict=True) if x!=y])
    return result,preview,rows,stats


def sheet(results):
    lines=["# 附件 26　原文证据与局部异常逐项核对","",
           "[正文](../26-原文证据定位与局部异常隔离实现及回归.md)　·　[第三轮逐条对照](./24-第三轮逐条对照.md)　·　"
           "[回归统计](../../../../data/caac/evidence-v11/回归统计.json)","",
           "位置以所在条文正文为准，按 Unicode 字符从 0 起算，左闭右开。链接行号从 0 起算，动作编号沿用模型输入。","",
           "## 1　缺少可靠位置的动作","",
           "| 样本 | 动作 | 原候选编号与指向 | 总领句 | 分项与编号 | 动作位置 | 处理 |",
           "| --- | --- | --- | --- | --- | --- | --- |"]
    def pos(d):
        return f'[{d["start"]}, {d["end"]})'
    for data,g,rows,stats in results.values():
        for d in data["location_audit"]:
            def part(k):
                ref=data["spans"][d["fragments"][k]]
                return f'[{ref["start_offset"]}, {ref["end_offset"]})'
            if d["state"]=="held":
                h=label=place="—"
                if d.get("literal_candidate"):
                    place=pos(d["literal_candidate"])+"，仅供核对"
                status="编号与原词冲突，暂缓" if d["reason"]=="bad_selector" else d["reason"]
            else:
                h=part("header")
                label=data["spans"][d["fragments"]["number"]]["quote"]+" "+part("primary")
                place=part("focus")
                status="主动作，待角色复核" if d["state"]=="recovered" else "归入上层要求的内容"
            cid=d["cid"] or "未指定"
            if d.get("selector"):
                cid+=" "+d["selector"]["text"]+" "+pos(d["selector"])
            lines.append(f'| {d["sample_id"]} | {d["focus"]} | {cid} | {h} | {label} | {place} | {status} |')
    reasons=dict(different_sentence="跨句，范围不明",function_word="情态词或介词",method_as_entity="方式误作对象",
                 action="目标编号不存在",validated="通过",pending="待定",role_conflict="同片段角色冲突")
    sources_zh=dict(local_condition="原动作中的同句条件",model_selection="原角色回复",adjacent_scope="相邻位置限定")
    for data,g,rows,stats in results.values():
        for sid,audit in data["link_audit"].items():
            lines.extend(["",f"## 2　{sid} 的原始链接逐项校验","",
                         "| 行号 | 片段编号 | 用途 | 目标动作 | 原文及位置 | 校验结果 |",
                         "| ---: | ---: | --- | --- | --- | --- |"])
            slots=audit.get("slots",{})
            for item in audit["entries"]:
                term=item.get("edge")
                raw=term["text"]+" "+pos(term) if term else "—"
                i=item.get("slot")
                target=slots.get(str(i),{}).get("verb","无对应动作")
                status=reasons.get(item["reason"],item["reason"])
                lines.append(f'| {item["row"]} | {item.get("cid","—")} | {item.get("role","—")} | {i} {target} | {raw} | {status} |')
            lines.extend(["",f"### {sid} 按原动作编号核对","",
                          "| 编号 | 动作与位置 | 采用的证据 | 来源 | 进入候选图 |",
                          "| ---: | --- | --- | --- | --- |"])
            for row in audit.get("outcomes",[]):
                h=slots[str(row["slot"])]
                def describe(x):
                    return x["role"]+" · "+data["spans"][x["evidence_id"]]["quote"]
                proof="、".join(describe(x) for x in row["supports"])
                provenance="、".join(sources_zh.get(x["reason"],x["reason"]) for x in row["supports"])
                dest="是" if row["action_id"] in g["action_nodes"] else "暂缓"
                lines.append(f'| {row["slot"]} | {h["verb"]} {pos(h)} | {proof or "—"} | {provenance or "—"} | {dest} |')
    lines.extend(["","## 3　逐条回归","",
                  "每格按命中、误报、漏项计数。完整事件要求动作与六类角色同时匹配。渠道、对象等扩展用途不计入六类角色。","",
                  "| 样本 | 动作前 | 动作后 | 仅已定位动作后 | 角色前 | 角色后 | 完整事件前 | 完整事件后 | 候选图完整事件后 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"])
    for data,g,rows,stats in results.values():
        for i,r in enumerate(rows["after"]):
            def counts(stage,field):
                m=rows[stage][i]["scores"][field]
                return "/".join(str(m[t]) for t in ("tp","fp","fn"))
            values=[counts(stage,f) for f in ("action","relation","complete") for stage in ("before","after")]
            values.insert(2,counts("anchored_after","action"))
            lines.append("| "+ " | ".join([r["sample_id"],*values,counts("admitted_after","complete")])+" |")
    lines.extend(["","## 4　第三轮原定专项检查","",
                  "| 样本 | 检查内容 | 全候选前 | 全候选后 | 已定位前 | 已定位后 | 候选图前 | 候选图后 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"])
    checks=results["N"][3]["probes"]
    for i,d in enumerate(checks["after"]):
        values=["通过" if checks[k][i]["passed"] else "未通过" for k in
                ("before","after","anchored_before","anchored_after","admitted_before","admitted_after")]
        lines.append(f'| {d["sample"]} | {d["desc"]} | '+" | ".join(values)+" |")
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def main():
    results={k:evaluate(k) for k in "NGH"}
    OUT.mkdir(exist_ok=True)
    write=previous.old.prev.run.batch.write_json
    for name,(bundle,graph,rows,stats) in results.items():
        for key,obj in (("局部证据",bundle),("候选子图",graph),("评分差异",rows)):
            write(OUT/(name+"-"+key+".json"),obj)
        print(name,stats["after"]["action"],stats["after"]["relation"],stats["role_delta"])
    write(OUT/"回归统计.json",{k:r[3] for k,r in results.items()})
    sheet(results)


if __name__=="__main__":
    main()
