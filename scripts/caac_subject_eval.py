"""Frozen three-panel regression for v12. Labels only enter scoring after inference."""
from collections import Counter
from copy import deepcopy

import caac_subject_scope as engine
import caac_local_eval as old

p,require,read,score=old.p,old.require,old.read,old.score
v10=old.previous
aid,head,span=engine.aid,engine.head,engine.span
OUT=p.DATA/engine.VERSION
SHEET=p.KG/"27-主体与条件作用范围逐项核对.md"
ROLES=dict(actors="执行主体",recipients="接收方或被处理方",conditions="条件",exceptions="例外",materials="材料",times="时间")
BRANCH=dict(base="基础处置",severity="加重",accident="事故责任",crime="犯罪移送")
STAGES=("","anchored_","admitted_")


def load(k):
    plan,_,_,labs,hashes=v10.load(k)
    before,g0=(old.OUT/(k+"-"+key+".json") for key in ("局部证据","候选子图"))
    for f in (before,g0,old.OUT/"回归统计.json"):
        hashes[f.relative_to(p.ROOT).as_posix()]=p.sha(f.read_bytes())
    return plan,read(before),read(g0),labs,hashes


def verify(plan,prior,data,g):
    old.verify(plan,data,g)
    require(prior["groups"]==data["groups"] and prior["link_audit"]==data["link_audit"]
            and prior["location_audit"]==data["location_audit"],"Changed group or previous audit")
    nodes=g["action_nodes"]
    graph=g["graph"]
    reasons=engine.REASONS
    facts={aid(f):f for f in data["facts"] if f.get("action")}
    audit={x["action_id"]:x for x in data["subject_audit"]}
    require(len(data["facts"])==len(prior["facts"]) and len(audit)==len(data["subject_audit"]),"Changed inventory")
    for f,before in zip(data["facts"],prior["facts"],strict=True):
        if not f.get("action") or aid(f) not in audit:
            require(f==before,"Unattributed change")
            continue
        k=aid(f)
        require(f["action"]==before["action"] and all(f["fact"][s]==before["fact"][s] for s in
                ("kind","target","quote","source_span","focus","times","materials")),"Changed action or unrelated field")
        require(f["fact_id"]==before["fact_id"]==audit[k]["fact_id"],"Moved fact")
        require(audit[k]["status"]==f["status"] and audit[k]["remaining"]==f["remaining"],"Wrong admission state")
        if before["status"]=="hold" and f["status"]!="hold":
            require(audit[k]["released"] in ("exception_scope","actors[0]") and
                    before["remaining"]==[audit[k]["released"]] and not f["remaining"],"Released unrelated hold")
        for c in audit[k]["changes"]:
            require(c["action_id"]==k and c["rule"] in reasons and c in data["scope_changes"],"Detached change")
            if c["from_action"]:
                src=facts[c["from_action"]]
                require(src["job_id"]==f["job_id"] and src["target"]==f["target"] and
                        src["doc_version_id"]==f["doc_version_id"] and head(src)["end"]<=head(f)["start"],
                        "Cross-scope propagation")
        applied=[d for d in data["role_decisions"] if d["action_id"]==k and d["status"]=="applies"]
        require(set(f["role_ids"])=={d["role_id"] for d in applied},"Stale role ids")
        for field in ROLES:
            for i,word in enumerate(f["fact"][field]):
                name=f"{field}[{i}]"
                hits=[d for d in applied if d.get("field")==name]
                require(len(hits)==1 and hits[0]["text"]==word and
                        hits[0]["evidence_id"] in f["field_support"][name]["evidence_ids"],"Lost field binding")
        if k in nodes:
            edges=[x for x in graph["edges"] if x["from_node_id"]==nodes[k]]
            conds=[d["evidence_id"] for d in applied if d["role"]=="条件"]
            actual=[s for x in edges if x["relation_type"]=="REQUIRES_CONDITION" for s in x["evidence_ids"]]
            require(Counter(conds)==Counter(actual),"Changed graph condition")
            exc=[d["evidence_id"] for d in applied if d["role"]=="例外"]
            require(Counter(exc)==Counter(s for x in edges if x["relation_type"]=="EXCEPT_WHEN"
                                         for s in x["evidence_ids"]),"Exception lost")
            agencies=[e["attributes"]["source_term"] for e in edges if e["relation_type"] in ("RESPONSIBLE","ENFORCED_BY")]
            require(Counter(agencies)==Counter(f["fact"]["actors"]),"Stale actor edge")
    cases={e["action_id"]:e for e in data["consequences"]}
    for row in data["penalty_scope"]:
        k,proof=row["action_id"],row["evidence"]
        f=facts[k]
        require(set(proof.values())<=set(f["evidence_ids"]) and
                all(data["spans"][x]["unit_id"]==f["unit_id"] for x in proof.values()),"Wrong penalty scope proof")
        formula=data["condition_formulas"][k]
        expected=[proof[x] for x in ("common","local") if x in proof]
        require(formula["logic"]=="all" and [x["evidence_id"] for x in formula["parts"]]==expected,
                "Missing or leaking penalty branch")
        require([d["text"] for d in cases[k]["conditions"]]==f["fact"]["conditions"] and
                [d["text"] for d in cases[k]["agency"]]==f["fact"]["actors"],"Stale enforcement event")
        if "exception" in proof:
            require(f["fact"]["exceptions"]==[data["spans"][proof["exception"]]["quote"]],"Missing priority exception")
        if "destination" in proof:
            require(not cases[k]["party"] and [d["text"] for d in cases[k]["receiving_authority"]]==f["fact"]["recipients"],
                    "Authority treated as offender")
        if k in nodes:
            edges=[x["attributes"]["source_term"] for x in graph["edges"] if
                   x["from_node_id"]==nodes[k] and x["relation_type"]=="TARGETS_PARTY"]
            require(edges==[d["text"] for d in cases[k]["party"]],"Wrong party edge")


def evaluate(k):
    plan,before,g0,labs,hashes=load(k)
    snapshot=deepcopy(before)
    data=engine.normalize(plan,before)
    require(snapshot==before,"Prior evidence mutated")
    g=engine.preview(plan,data)
    verify(plan,before,data,g)
    scores,rows,probes={},{},{}
    baseline=read(old.OUT/"回归统计.json")[k]
    for phase,bundle,graph in (("before",before,g0),("after",data,g)):
        scores[phase+"_nodes"]=len(graph["action_nodes"])
        for prefix,sub in zip(STAGES,(bundle,old.anchored(plan,bundle),v10.admitted(bundle,graph)),strict=True):
            stage=prefix+phase
            rows[stage]=score.evaluate(labs,sub)
            scores[stage]=score.summary(rows[stage])
            if k=="N":
                allowed={aid(f) for f in sub["facts"] if f.get("action")} if prefix else None
                probes[stage]=v10.third.probes(labs,rows[stage],bundle,allowed)
    for prefix in STAGES:
        a,z=prefix+"before",prefix+"after"
        require(scores[a]==baseline[z] and (k!="N" or probes[a]==baseline["probes"][z]),"Baseline drift")
        scores[prefix+"role_delta"]=v10.old.prev.changes(rows[a],rows[z])
    for m in ("action","relation","complete",*ROLES):
        require(len({scores[x][m]["tp"]+scores[x][m]["fn"] for x in rows})==1,"Denominator drift")
    require(scores["before"]["action"]==scores["after"]["action"] and
            scores["anchored_before"]["action"]==scores["anchored_after"]["action"],"Changed predicate")
    scores.update(samples=len(plan),hashes=hashes,probes=probes,
        rules=dict(Counter(x["rule"] for a in data["subject_audit"] for x in a["changes"])),
        releases=dict(Counter(a["released"] for a in data["subject_audit"] if a["released"])),
        touched_samples=sorted({a["sample_id"] for a in data["subject_audit"]}),
        changed_samples=[x["sample_id"] for x,y in zip(rows["before"],rows["after"],strict=True) if x!=y])
    return data,g,rows,scores


def point(d):
    return f'{d["text"]} [{d["start"]}, {d["end"]})'


def sheet(results):
    lines=["# 附件 27　主体与条件作用范围逐项核对","",
           "[正文](../27-主体与条件作用范围识别实现及回归.md)　·　[第三轮原文和参考](./24-第三轮逐条对照.md)　·　"
           "[回归统计](../../../../data/caac/subjects-v12/回归统计.json)","",
           "各区间按原条文从 0 起算，左闭右开。进入候选图只表示动作通过当前规则校验。"
           "接收机关、邀请对象与补救受益方仍按实际语义保留在角色记录中。","",
           "## 1　共同前提与分支","",
           "| 样本 | 动作 | 分支 | 执行机关 | 被处理方 | 移送接收方 | 局部条件 | 例外 |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for data,g,rows,stats in results.values():
        facts={aid(f):f for f in data["facts"] if f.get("action")}
        common={}
        for row in data["penalty_scope"]:
            k=row["action_id"]
            def field(name):
                if name not in row["evidence"]:
                    return "—"
                s=data["spans"][row["evidence"][name]]
                return f'{s["quote"]} [{s["start_offset"]}, {s["end_offset"]})'
            common[row["sample_id"]]=field("common")
            party="—" if "destination" in row["evidence"] else field("party")
            lines.append("| "+" | ".join([row["sample_id"],point(head(facts[k])),BRANCH[row["kind"]],
                         field("agency"),party,field("destination"),field("local"),field("exception")])+" |")
        for sid,c in common.items():
            lines.extend(["",f"- {sid} 各分支的共同前提为“{c}”。"])
    lines.extend(["","## 2　按动作核对变化","",
                  "下表保留角色调整和明确排除的候选。已有待定项转为排除时，前后计分字段可能相同。"])
    for k,(data,g,rows,stats) in results.items():
        facts={aid(f):f for f in data["facts"] if f.get("action")}
        for sid in stats["touched_samples"]:
            lines.extend(["",f"### {sid}","",
                          "| 动作 | 角色 | 变更前 | 变更后 | 依据 | 候选图 |","| --- | --- | --- | --- | --- | --- |"])
            for a in data["subject_audit"]:
                if a["sample_id"]!=sid:
                    continue
                f=facts[a["action_id"]]
                before=a["before"]["fields"]
                changes=[(label,"、".join(before[r]) or "—","、".join(f["fact"][r]) or "—")
                         for r,label in ROLES.items() if before[r]!=f["fact"][r]]
                if not changes:
                    changes=[("位置或候选状态","原字段保留","见下方依据")]
                rules="，".join(dict.fromkeys(engine.REASONS[c["rule"]] for c in a["changes"])) or "核验同一处置链"
                dest="进入" if aid(f) in g["action_nodes"] else "暂缓"
                for role,x,y in changes:
                    lines.append(f'| {point(head(f))} | {role} | {x} | {y} | {rules} | {dest} |')
            for a in data["subject_audit"]:
                if a["sample_id"]!=sid:
                    continue
                name=point(head(facts[a["action_id"]]))
                changes=[]
                for x in a["changes"]:
                    result="采用" if x["op"]=="apply" else "排除"
                    source="，来源动作“"+point(head(facts[x["from_action"]]))+"”" if x["from_action"] else ""
                    changes.append(f'{result}{x["role"]}“{point(x["term"])}”{source}')
                if changes:
                    lines.extend(["",f'- {name}　'+"。".join(changes)+"。"])
    lines.extend(["","## 3　第三轮专项检查","",
                  "| 样本 | 检查 | 全候选原 | 全候选新 | 已定位原 | 已定位新 | 候选图原 | 候选图新 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"])
    checks=results["N"][3]["probes"]
    for i,x in enumerate(checks["after"]):
        v=["通过" if checks[prefix+phase][i]["passed"] else "未通过" for prefix in STAGES for phase in ("before","after")]
        lines.append(f'| {x["sample"]} | {x["desc"]} | '+" | ".join(v)+" |")
    lines.extend(["","## 4　全候选仍有差异的角色","",
                  "按冻结参考列出漏项和多项，便于区分边界、类别、用途以及证据位置差异。","",
                  "| 样本 | 动作 | 字段 | 差异 | 片段及区间 |","| --- | --- | --- | --- | --- |"])
    for _,_,rows,_ in results.values():
        for row in rows["after"]:
            for key,side in (("missed","漏项"),("extra","多项")):
                for (kind,(x,y,w)),role,(a,b,phrase) in row["errors"]["relation"][key]:
                    lines.append(f'| {row["sample_id"]} | {kind} · {w} [{x}, {y}) | {ROLES[role]} | {side} | {phrase} [{a}, {b}) |')
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def main():
    results={k:evaluate(k) for k in "NGH"}
    OUT.mkdir(exist_ok=True)
    write=v10.old.prev.run.batch.write_json
    for name,(data,graph,rows,stats) in results.items():
        for key,obj in (("主体与条件证据",data),("候选子图",graph),("评分差异",rows)):
            write(OUT/(name+"-"+key+".json"),obj)
        print(name,stats["after"]["relation"],stats["after_nodes"],stats["role_delta"])
    write(OUT/"回归统计.json",{k:r[3] for k,r in results.items()})
    sheet(results)


if __name__=="__main__":
    main()
