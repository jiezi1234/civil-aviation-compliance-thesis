"""Evidence-checked role projections over an immutable action bundle."""
from collections import defaultdict
from copy import deepcopy
import re

import caac_action_links as prior
import caac_batch as batch
import caac_evidence_links as ev
import caac_role_candidates as rc
import caac_role_scope as scope
import caac_prompt_pilot as p

graph = prior.graph


def checked_span(idx, seg, obj):
    key = idx.add(seg,scope.span(obj))
    ev.check(idx.spans[key]["quote"]==obj["text"],"Role evidence differs from corpus")
    return key


def bind(idx, seg, f, decisions, groups):
    """Do not edit the source quote. Carry external occurrences via explicit evidence links."""
    head = f["action"]["focus"]
    action_ev = checked_span(idx,seg,head)
    old = f["fact"]
    old_support = f["field_support"]
    roles = tuple(p.LISTS[:-1])
    if "source_span" not in old or not f["support_roles"].get("primary"):
        raise ValueError("Missing primary evidence")
    proof = old["source_span"]
    primary = idx.add(seg,(proof["start"],proof["end"]))
    ev.check(primary in f["support_roles"]["primary"] and idx.spans[primary]["quote"]==old["quote"]
             and proof["body_sha256"]==seg["body_sha256"] and proof["unit_id"]==seg["unit_id"],
             "Unverified source")
    f["prior_role_state"]=dict(status=f["status"],remaining=list(f["remaining"]))
    f["fact"] = dict(old,**{k:[] for k in roles})
    f["field_support"] = {k:v for k,v in old_support.items() if k.split("[")[0] not in roles}
    f["links"] = [v for v in f["links"] if v["field"].split("[")[0] not in roles]
    f["role_ids"] = []
    f["scope_evidence"] = []
    resolved = set()
    multi = False
    for d in decisions:
        d["fact_id"] = f["fact_id"]
        d["sample_id"] = f["sample_id"]
        d["role_id"] = graph.uid("role",f["action"]["action_id"],d["role"],scope.span(d))
        evidence = checked_span(idx,seg,d)
        d["evidence_id"] = evidence
        ids = [action_ev,evidence]
        if "host_span" in d:
            d["host_id"] = idx.add(seg,tuple(d["host_span"]))
            ids.append(d["host_id"])
        if "original" in d:
            ids.append(checked_span(idx,seg,d["original"]))
        if "components" in d:
            ids.extend(idx.add(seg,tuple(v)) for v in d["components"])
        if d["role"] in ("时间","接收","被处理","材料","执行","条件") and d["status"] == scope.APPLY:
            if not (proof["start"]<=d["start"]<d["end"]<=proof["end"]):
                multi = True
        if d["status"]!=scope.APPLY:
            continue
        for g in groups:
            if d["candidate"] in g["children"] and d["role"]==g["role"]:
                d["group_id"]=g["group_id"]
                ids.append(g["evidence_id"])
        f["scope_evidence"].extend(ids)
        f["role_ids"].append(d["role_id"])
        field = scope.FIELDS.get(d["role"])
        if not field:
            continue
        if (field=="recipients" and (d["role"]=="被处理")!=(old["kind"]=="后果")):
            raise ValueError("Invalid recipient endpoint")
        i = len(f["fact"][field])
        name = f"{field}[{i}]"
        f["fact"][field].append(d["text"])
        d["field"] = name
        support = sorted(set(ids+[primary]))
        if proof["start"]<=d["start"] and d["end"]<=proof["end"]:
            f["field_support"][name] = dict(mode="literal",locations=[list(scope.span(d))],evidence_ids=support)
        else:
            f["field_support"][name] = dict(mode="role_scope",evidence_ids=support)
            f["links"].append(dict(field=name,rule="role_scope",status="linked",mention_id=action_ev,
                                   source_id=evidence,context_id=primary,part_ids=[],reason=d["reason"]))
        for j,text in enumerate(old[field]):
            if text == d["text"]:
                resolved.add(f"{field}[{j}]")
    # Clear only previously unresolved fields now backed by a verified source occurrence.
    if old["times"] and all(any(d["status"]==scope.APPLY and d["text"]==v and d["role"]=="材料时间"
                                 and "host_id" in d for d in decisions) for v in old["times"]):
        resolved.add("check_time_scope")
    f["action"]["warnings"] = [v for v in f["action"]["warnings"] if v not in resolved]
    f["remaining"] = [v for v in f["remaining"] if v not in resolved]
    if any(d["role"]=="例外" and d["status"]==scope.HOLD for d in decisions):
        f["remaining"].append("exception_scope")
    if any(d["status"]==scope.HOLD and d["reason"]=="mixed_combination" for d in decisions):
        f["remaining"].append("role_combination")
    for group in groups:
        if not set(group["member_ids"]) <= {d["evidence_id"] for d in decisions
                if d.get("group_id")==group["group_id"] and d["status"]==scope.APPLY}:
            f["remaining"].append("partial_role_group")
    if f["remaining"] or f["action"]["warnings"] or f.get("context_warnings"):
        f["status"]="hold"
    elif f["status"]=="hold" and not f["prior_role_state"]["remaining"]:
        f["status"]="hold"
    else:
        f["status"]="multi" if multi or f["status"]=="multi" else "direct"
    f["scope_evidence"] = sorted(set(f["scope_evidence"]))
    f["evidence_ids"] = sorted(set(f["evidence_ids"]+f["scope_evidence"]))


def build(plan, base, records):
    """Project the original fact view for strict evaluation and keep the richer role decisions."""
    ev.check(len(plan)==len(records) and len({j["job_id"] for j,s in plan})==len(plan),"Incomplete plan")
    result = deepcopy(base)
    idx = ev.Index(prior.source_rows(plan))
    result.update(role_decisions=[],role_groups=[],version="roles-v4")
    facts = defaultdict(list)
    for f in result["facts"]:
        facts[f["job_id"]].append(f)
    ev.check(set(facts)=={job["job_id"] for job,_ in plan},"Job set changed")
    for (job,sid),rec in zip(plan,records,strict=True):
        rows = facts[job["job_id"]]
        ev.check(rec["job_id"]==job["job_id"] and rec["sample_id"]==sid and
                 all(f["sample_id"]==sid and f["review_status"]=="pending" for f in rows),"Wrong task")
        ev.check(rec["state"]=="success" and not rec["issues"],"Incomplete role round")
        inv = rc.inventory(job,rows)
        ev.check(rec["signature"]==batch.fingerprint(inv),"Changed action inventory")
        src = p.targets(job)
        for seg in src.values():
            idx.bind(seg)
        engine = scope.Scope(job,inv,rows,result["groups"])
        decisions = engine.run(rec["links"])
        for slot,h in inv["slots"].items():
            seg = src[h["target"]]
            f = engine.fact(slot)
            local = [v for v in decisions if v["slot"]==slot]
            groups = []
            for g in engine.sets:
                if g["slot"]!=slot:
                    continue
                parent = inv["candidates"][g["parent"]]
                uid = graph.uid("role_group",h["action_id"],g["role"],scope.span(parent))
                group = dict(g,group_id=uid,action_id=h["action_id"],evidence_id=checked_span(idx,seg,parent),
                             member_ids=[checked_span(idx,seg,inv["candidates"][v]) for v in g["children"]])
                groups.append(group)
            bind(idx,seg,f,local,groups)
            for gid in f["action"]["group_ids"]:
                g=result["groups"][gid]
                if g["axis"]=="conditions" and any(not any(
                        d["role"]=="条件" and d["status"]==scope.APPLY and scope.contains(alt,d)
                        for d in local) for alt in g["alternatives"]):
                    f["remaining"].append("partial_condition_group")
                    f["status"]="hold"
            result["role_groups"].extend(groups)
        result["role_decisions"].extend(decisions)
    ev.check(all(result["spans"].get(k,v)==v for k,v in idx.spans.items()),"Conflicting evidence")
    result["spans"].update(idx.spans)
    for old,new in zip(base["facts"], result["facts"],strict=True):
        ev.check(all(old["fact"][k]==new["fact"][k] for k in ("kind","focus","quote","source_span","target"))
                 and old.get("action",{}).get("action_id")==new.get("action",{}).get("action_id"),
                 "Action drift")
    return result


def graph_timing(t):
    schema = graph.FIELDS["structures"]["Timing"]
    saved = {k:v for k,v in t.items() if k in {**schema["required"],**schema["optional"]}}
    if saved.get("unit") and saved["unit"] not in graph.FIELDS["enums"]["TimeUnit"]:
        saved.pop("value",None)
        saved.pop("unit")
        saved["kind"]="unspecified"
    graph.fields(saved,schema)
    return saved


def preview(plan,bundle):
    """Extend the v3 draft. Do not convert collaboration to responsibility or an object to an addressee."""
    raw = prior.preview(plan,bundle)
    data = raw["graph"]
    graph_out = graph.Graph()
    graph_out.nodes = {v["node_id"]:v for v in data["nodes"]}
    graph_out.edges = {v["assertion_id"]:v for v in data["edges"]}
    graph_out.evidence = {v["evidence_id"]:v for v in data["evidence"]}
    for key,edge in list(graph_out.edges.items()):
        if edge["relation_type"]!="NOTIFIES":
            continue
        head = graph_out.nodes[edge["from_node_id"]]["attributes"]["action_text"]
        if head=="抄送":
            del graph_out.edges[key]
            for sid in edge["evidence_ids"]:
                graph_out.link("NOTIFIES",edge["from_node_id"],edge["to_node_id"],sid,
                               source_term=edge["attributes"]["source_term"],recipient_role="copy")
    action_nodes = raw["action_nodes"]
    facts = {f["fact_id"]:f for f in bundle["facts"]}
    applicable = [d for d in bundle["role_decisions"] if d["status"]==scope.APPLY and d["action_id"] in action_nodes]
    for aid,node in action_nodes.items():
        roles = [v for v in applicable if v["action_id"]==aid]
        attrs = graph_out.nodes[node]["attributes"]
        times = [v for v in roles if v["role"]=="时间"]
        channels = [v for v in roles if v["role"]=="渠道"]
        if len(times)==1:
            attrs["timing"] = graph_timing(times[0]["timing"])
        if len(channels)==1:
            attrs["channel"] = channels[0]["text"]
        combos = [bundle["spans"][g["evidence_id"]]["quote"] for g in bundle["role_groups"]
                  if g["action_id"]==aid]
        if combos:
            attrs["combination_text"] = " / ".join(([attrs["combination_text"]]
                                                    if attrs.get("combination_text") else [])+combos)
        # Other temporal meanings remain attached to their own hosts, never to Requirement.timing.
        condition_groups = [raw["groups"][k] for k in raw["actions"][aid]["group_ids"]
                            if raw["groups"][k]["axis"]=="conditions"]
        for d in roles:
            r, term, sid = d["role"],d["text"],d["evidence_id"]
            f = facts[d["fact_id"]]
            identity = [f["doc_version_id"],f["unit_id"],d["start"],d["end"]]
            if r=="材料":
                target = graph_out.node("Material",identity,dict(name=term,material_type="表单" if term.endswith(
                    ("表","表》")) else "材料",scope=f["doc_version_id"]),sid)
                attrs = dict(usage=f["fact"]["focus"],source_term=term)
                if d.get("qualifier"):
                    attrs["qualifier"]=d["qualifier"]
                graph_out.link("USES_MATERIAL",node,target,sid,**attrs)
            elif r=="对象" and re.search(r"(?:飞行器|航空器|物品|设施|设备|系统|标志|车辆|跑道|货物|船舶|装置)$",term):
                target = graph_out.node("RegulatedObject",identity,dict(name=term,object_type="原文对象",
                                        scope=f["doc_version_id"]),sid)
                graph_out.link("REGULATES_OBJECT",node,target,sid,source_term=term)
            elif r in ("条件","例外"):
                if r=="条件" and any(any(scope.contains(v,d) for v in group["alternatives"])
                                      for group in condition_groups):
                    continue
                target = graph_out.node("Condition",identity,dict(description=term),sid)
                relation = "REQUIRES_CONDITION" if r=="条件" else "EXCEPT_WHEN"
                graph_out.link(relation,node,target,sid,logic_path=["literal",d["role_id"]])
    return dict(raw,graph=graph_out.export(),roles=applicable,
                role_groups=[g for g in bundle["role_groups"] if g["action_id"] in action_nodes])
