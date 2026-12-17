"""Version 7, post-role action normalization with source-grounded sanction events."""
from collections import defaultdict
from copy import deepcopy
import re

import caac_event_boundaries as rules
import caac_action_links as actions
import caac_role_recheck as previous
import caac_role_links as roles
import caac_role_scope as scope

p,sc,ev,graph=actions.p,actions.scope,actions.ev,actions.graph
VERSION="events-v7"

# An unambiguous named offender, its violation, then an explicit enforcement body.
VIOLATION=re.compile(r"(?:^|[。\n]|第[一二三四五六七八九十百千零〇\d]+条)\s*"
                     r"(?P<condition>(?P<party>(?:[\u4e00-\u9fff]{0,24}?(?:单位|企业|机构|厂商|制造商|经营人|承运人|公司)|"
                     r"[\u4e00-\u9fff]{1,24}?人))"
                     r"违反[^。；;\n：:]{1,110}?的)[，,]由(?P<agency>[^，,；;。的\n]{2,32}?(?:机关|部门|管理局|局))$")


def hold(f,reason):
    if reason not in f["remaining"]:
        f["remaining"].append(reason)
    f["status"]="hold"


def proposed_action(parent,pos,index):
    """A rule-only predicate gets its own ID and review state, not the parent's roles."""
    f={k:deepcopy(parent[k]) for k in ("job_id","sample_id","target","unit_id","doc_version_id")}
    orig=parent["fact"]
    raw={k:deepcopy(orig[k]) for k in ("target","quote","source_span")}
    raw.update(kind=pos["kind"],focus=pos["word"],uncertain="规则补出，角色待核",**{k:[] for k in p.LISTS})
    primary=list(parent["support_roles"]["primary"])
    f.update(fact=raw,index=index,source_route="event_rule",review_status="pending",
             source_flags=["rule_only"],parent_fact_id=parent["fact_id"],links=[],field_support={},
             fact_id=graph.uid("derived_fact",parent["fact_id"],pos),status="hold",
             evidence_ids=primary.copy(),support_roles=dict(primary=primary),candidate_roles={},
             remaining=["rule_only_action"])
    return f


def collect(job,rows):
    src=p.targets(job)
    planned=[]
    for f in rows:
        if f["status"]=="quarantine" or "source_span" not in f["fact"]:
            planned.append(None)
            continue
        planned.append(rules.propose(src[f["target"]],f))
    # Stop if two edits would collapse distinct events, even if they share a name.
    for i,pos in enumerate(planned):
        if not pos or not pos["reason"]:
            continue
        if any(j!=i and q and q["target"]==pos["target"] and
               max(pos["a"],q["a"])<min(pos["b"],q["b"]) for j,q in enumerate(planned)):
            return None
    fresh=[]
    index=max((f["index"] for f in rows),default=-1)+1
    for f,pos in zip(rows,planned,strict=True):
        if not pos:
            continue
        for new in rules.extra(src[f["target"]],f,pos):
            if any(other and new["target"]==other["target"] and
                   max(other["a"],new["a"])<min(other["b"],new["b"])
                   for other in planned+[x[1] for x in fresh]):
                continue
            fresh.append((proposed_action(f,new,index),new))
            index+=1
    rows.extend(f for f,pos in fresh)
    return planned+[pos for f,pos in fresh]


def decorate(seg,pos,act):
    if act["focus"]["text"] in rules.CODES:
        act["action_code"]=rules.CODES[act["focus"]["text"]]
    if pos["reason"]=="explicit_prohibition":
        m=list(rules.PROHIBITION.finditer(seg["text"],0,pos["a"]))[-1]
        act["modal"]=sc.evidence(seg,*m.span())
        act["expression"]=sc.evidence(seg,m.start(),act["clause"]["end"]-seg["start"])
    if pos["reason"]=="independent_limit":
        n=rules.number(pos["limit"])
        if n is not None:
            act["comparison_basis"]=pos["metric"]
            act["threshold"]=dict(source_text=act["expression"]["text"],
                                  operator=sc.COMPARE[pos["word"]][1],
                                  value=int(n) if n==int(n) else float(n),unit=pos["unit"])


def fragments(src,rows):
    heads={}
    for f in rows:
        if f["status"]=="quarantine" or not f.get("action"):
            continue
        seg=src[f["target"]]
        a,b=rules.position(seg,f)
        heads[f["fact_id"]]=dict(target=f["target"],a=a,b=b,word=f["fact"]["focus"],
                                 branch=f["action"]["branch"])
    embedded={}
    for parent in rows:
        if parent["fact_id"] not in heads:
            continue
        outer=heads[parent["fact_id"]]
        seg=src[parent["target"]]
        for k,inner in heads.items():
            if (inner["b"]+seg["start"]<=parent["fact"]["source_span"]["end"] and
                    rules.embedded(seg["text"],outer,inner)):
                embedded[k]=parent["fact_id"]
    return embedded


def replace_actions(job,rows,bundle,idx):
    src=p.targets(job)
    excluded=fragments(src,rows)
    original=list(rows)
    rows[:]=[f for f in rows if f["fact_id"] not in excluded]
    positions=collect(job,rows)
    if positions is None:
        rows[:]=original
        for f in rows:
            if f.get("action") and f["status"]!="quarantine":
                hold(f,"overlapping_event_candidates")
        return
    if not excluded and not any(pos and pos["reason"] for pos in positions):
        return
    for f in original:
        if f["fact_id"] in excluded:
            aid=f["action"]["action_id"]
            bundle["embedded"].append(dict(fact=f,parent_fact_id=excluded[f["fact_id"]],
                roles=[d for d in bundle["role_decisions"] if d["fact_id"]==f["fact_id"]],
                role_groups=[g for g in bundle["role_groups"] if g["action_id"]==aid]))
            bundle["role_groups"]=[g for g in bundle["role_groups"] if g["action_id"]!=aid]
            for d in bundle["role_decisions"]:
                if d.get("from_action")==aid and d["fact_id"] not in excluded:
                    d["prior_from_action"]=d.pop("from_action")
                    hold(next(r for r in rows if r["fact_id"]==d["fact_id"]),"embedded_role_source")
    items=[dict(f["fact"],kind=pos["kind"]) if pos else f["fact"]
           for f,pos in zip(rows,positions,strict=True)]
    details,groups=sc.organize(job,positions,items)
    old_groups={k for f in original for k in f.get("action",{}).get("group_ids",[])}
    for k in old_groups:
        bundle["groups"].pop(k,None)
    bundle["groups"].update(groups)
    for i,act in details.items():
        pos,f=positions[i],rows[i]
        seg=src[pos["target"]]
        before=f.get("action",{})
        old_id=before.get("action_id")
        role_ids={}
        if not pos["reason"]:
            act=deepcopy(before)
            act["group_ids"]=details[i]["group_ids"]
            act["warnings"]=sorted(set(act["warnings"]+details[i]["warnings"]))
        else:
            act["warnings"]=sorted(set(before.get("warnings",[])+act["warnings"]))
            decorate(seg,pos,act)
            new_id=act["action_id"]
            orig=f["fact"]
            change=dict(sample_id=f["sample_id"],fact_id=f["fact_id"],old_id=old_id,
                        old_focus=before.get("focus"),old_kind=orig["kind"] if "parent_fact_id" not in f else None,
                        reason=pos["reason"],action_id=new_id,focus=act["focus"],kind=pos["kind"])
            bundle["event_changes"].append(change)
            orig.update(focus=pos["word"],kind=pos["kind"])
            if not old_id:
                hold(f,"new_action_role_review")
            start,end=scope.span(act["focus"])
            f["field_support"]["focus[0]"]=dict(mode="literal",locations=[[start,end]],
                                                   evidence_ids=list(f["support_roles"]["primary"]))
            for group in bundle["role_groups"]:
                if old_id and group["action_id"]==old_id:
                    old_key=group["group_id"]
                    group["action_id"]=new_id
                    group["group_id"]=graph.uid("event_role_group",new_id,old_key)
                    role_ids[old_key]=group["group_id"]
            for d in bundle["role_decisions"]:
                if d["fact_id"]==f["fact_id"]:
                    d["action_id"]=new_id
                    if d.get("group_id") in role_ids:
                        d["group_id"]=role_ids[d["group_id"]]
                if old_id and d.get("from_action")==old_id:
                    d["from_action"]=new_id
        f["action"]=act
        actions.attach(idx,seg,f,act,groups)
        for warning in act["warnings"]:
            hold(f,warning)


def role(f,local,role_name,term,reason):
    """Add an evidence-backed role, or resolve an already present model proposal."""
    match=next((d for d in local if d["role"]==role_name and scope.span(d)==scope.span(term)),None)
    if match:
        if match["status"]==scope.HOLD and match["reason"]=="cross_branch" and match["origin"]=="model":
            match["previous_reason"]=match["reason"]
            scope.decide(match,scope.APPLY,reason)
        return
    local.append(dict(term,slot=local[0]["slot"] if local else None,target=f["target"],
                      action_id=f["action"]["action_id"],role=role_name,origin="event_rule",
                      status=scope.APPLY,reason=reason,host_type="action",candidate=None))
    if role_name=="时间":
        local[-1]["timing"]=rules.clock.structured(term["text"])


def document_object(f,local,groups):
    """Document governed by the compound. A repeated title alone cannot express a listed condition."""
    head=f["action"]["focus"]
    for d in list(local):
        if (d["role"]!="对象" or d["status"]!=scope.APPLY or d["start"]!=head["end"] or
                not re.fullmatch(r"(?:《[^《》]+》|[^，,；;。\n]{0,18}(?:手册|预案|方案|计划|标准|规程|制度|规定|办法|细则|大纲))",d["text"])):
            continue
        term={k:d[k] for k in ("start","end","text")}
        role(f,local,"材料",term,"document_operation")
        for child in local:
            if (child["role"]=="条件" and child["text"]==d["text"] and child["status"]==scope.APPLY and
                    any(g["axis"]=="conditions" and any(scope.contains(alt,child) and
                        alt["end"]>child["end"] for alt in g["alternatives"]) for g in groups)):
                scope.decide(child,scope.EXCLUDE,"noun_in_trigger")
                hold(f,"partial_condition_group")


def sanction_context(seg,rows,by_fact):
    """An explicitly governed semicolon chain. Never cross a new subject or a sentence."""
    t,off=seg["text"],seg["start"]
    context=None
    for f in sorted(rows,key=lambda f:f["action"]["focus"]["start"]):
        head=f["action"]["focus"]
        a,b=head["start"]-off,head["end"]-off
        if f["fact"]["kind"]!="后果":
            context=None
            continue
        local=by_fact[f["fact_id"]]
        lead=VIOLATION.search(t[:a])
        if lead and re.search(r"^第|^(?:对|由|当|若|凡|如|因|对于)|或者|以及|和|违反|未|不得|应当",lead["party"]):
            lead=None
        if lead and head["text"] in ("责令","警告","处","处以","没收","吊销"):
            context={k:sc.evidence(seg,*lead.span(k)) for k in ("condition","party","agency")}
            if not any(d["role"]=="执行" and d["status"]==scope.APPLY and
                       scope.span(d)==scope.span(context["agency"]) for d in local):
                context=None
                continue
        elif context:
            gap=t[prev:a]
            match=re.fullmatch(r"[^。；;\n]*[；;]\s*(.+)",gap)
            if (not match or not previous.BRANCH.fullmatch(match[1]) or
                    re.search(r"但|另由|改由|并由|转由",gap) or head["text"] not in rules.TYPES):
                context=None
        if not context:
            continue
        if any(d["status"]==scope.HOLD and d["role"] in ("执行","被处理") and
               d["reason"]!="cross_branch" for d in local):
            context=None
            continue
        if any(d["status"]==scope.APPLY and d["role"] in ("执行","被处理") and
               scope.span(d)!=scope.span(context["agency" if d["role"]=="执行" else "party"]) for d in local):
            context=None
            continue
        prev=b
        for d in local:
            if (d["role"]=="条件" and scope.contains(context["condition"],d) and
                    scope.span(d)!=scope.span(context["condition"]) and d["status"]!=scope.EXCLUDE):
                scope.decide(d,scope.EXCLUDE,"part_of_violation")
        for name,k in (("执行","agency"),("被处理","party"),("条件","condition")):
            role(f,local,name,context[k],"explicit_violation")
        f["violation"]=context.copy()

def rebind(f,local,idx,seg,groups):
    """Refresh field links after changing an action anchor or a role."""
    state=f.get("prior_role_state")
    history=f["remaining"].copy()
    proof=f.get("scope_evidence",[])
    old_status=f["status"]
    for d in local:
        d.pop("field",None)
    roles.bind(idx,seg,f,local,groups)
    f["scope_evidence"]=sorted(set(proof+f["scope_evidence"]))
    if state is not None:
        f["prior_role_state"]=state
    f["remaining"]=sorted(set(history+f["remaining"]))
    if f["remaining"] or old_status=="hold":
        f["status"]="hold"


def contextual_materials(f,local,groups):
    # Documents missing in the violation are evidence of the trigger, not papers
    # which the enforcing authority must use to carry out the sanction.
    condition=f["violation"]["condition"]
    if not re.search(r"(?:未|没有|未按规定)(?:随附|提交|提供|附具|出示)",condition["text"]):
        return
    selected=[d for d in local if d["role"]=="材料" and d["status"]==scope.APPLY
              and scope.contains(condition,d)]
    ids={d["evidence_id"] for d in selected}
    for group in list(groups):
        if group["action_id"]!=f["action"]["action_id"] or group["role"]!="材料":
            continue
        if set(group["member_ids"])<=ids:
            groups.remove(group)
            f.setdefault("violation_groups",[]).append(group)
        else:
            ids.difference_update(group["member_ids"])
    for d in selected:
        if d["evidence_id"] in ids:
            scope.decide(d,scope.EXCLUDE,"violation_material")
            f.setdefault("violation_materials",[]).append({k:d[k] for k in ("start","end","text")})


def event_record(f,local,idx,seg):
    act=f["action"]
    event=rules.classify(seg,act)
    event.update(action_id=act["action_id"],fact_id=f["fact_id"],sample_id=f["sample_id"],
                 unit_id=f["unit_id"],doc_version_id=f["doc_version_id"])
    for key,name in (("执行","agency"),("被处理","party"),("条件","conditions")):
        event[name]=[{k:d[k] for k in ("start","end","text")} for d in local
                     if d["role"]==key and d["status"]==scope.APPLY]
    if f.get("violation"):
        event["violation"]=f["violation"]["condition"]
        event["branch_conditions"]=[v for v in event["conditions"] if v!=event["violation"]]
        event["violation_materials"]=f.get("violation_materials",[])
    if event.get("ambiguous"):
        hold(f,"unclear_order_scope")
    if rules.NEGATIVE.search(seg["text"][:act["focus"]["start"]-seg["start"]]):
        hold(f,"negated_consequence")
    if "fine" in event:
        proof=f["fact"]["source_span"]
        if not scope.contains(proof,event["fine"]["expression"]):
            hold(f,"fine_outside_quote")
        if event["head"]!=event["fine"]["head"]:
            hold(f,"unresolved_fine_head")
        if event["fine"]["status"]!="parsed":
            hold(f,"unverified_amount")
    if event["category"]=="罚款" and "fine" not in event:
        hold(f,"unverified_amount")
    ids=set()
    def visit(value):
        if isinstance(value,dict):
            if {"start","end","text"}<=value.keys():
                sid=roles.checked_span(idx,seg,value)
                ids.add(sid)
            else:
                for child in value.values():
                    visit(child)
        elif isinstance(value,list):
            for child in value:
                visit(child)
    visit(event)
    event["evidence_ids"]=sorted(ids)
    event["status"]=f["status"]
    f["evidence_ids"]=sorted(set(f["evidence_ids"])|ids)
    return event


def normalize(plan,original):
    if original.get("version")!="roles-v6":
        raise ValueError("Expected the reviewed role bundle")
    data=deepcopy(original)
    data.update(version=VERSION,event_changes=[],consequences=[],embedded=[])
    idx=ev.Index(actions.source_rows(plan))
    by_job=defaultdict(list)
    by_fact=defaultdict(list)
    for d in data["role_decisions"]:
        by_fact[d["fact_id"]].append(d)
    for f in data["facts"]:
        by_job[f["job_id"]].append(f)
    ev.check(set(by_job)=={j["job_id"] for j,_ in plan} and len(by_job)==len(plan),"Invalid event plan")
    for job,sid in plan:
        rows=by_job[job["job_id"]]
        src=p.targets(job)
        for seg in src.values():
            idx.bind(seg)
        for f in rows:
            ev.check(f["sample_id"]==sid and f["review_status"]=="pending","Wrong sample")
            if f["status"]!="quarantine":
                ev.check(f["unit_id"]==src[f["target"]]["unit_id"] and
                         f["doc_version_id"]==src[f["target"]]["doc_version_id"],"Wrong target")
        replace_actions(job,rows,data,idx)
        changed={x["action_id"]:x["reason"] for x in data["event_changes"]}
        for k,seg in src.items():
            current=[f for f in rows if "action" in f and f["target"]==k and f["status"]!="quarantine"]
            sanction_context(seg,current,by_fact)
            for f in current:
                local=by_fact[f["fact_id"]]
                act=f["action"]
                reason=changed.get(act["action_id"])
                if f.get("violation"):
                    contextual_materials(f,local,data["role_groups"])
                if reason=="compound":
                    document_object(f,local,[data["groups"][k] for k in act["group_ids"]])
                if reason=="independent_limit":
                    m=rules.PERIOD.fullmatch(act["clause"]["text"])
                    if m:
                        offset=act["clause"]["start"]-seg["start"]
                        role(f,local,"时间",sc.evidence(seg,offset+m.start("term"),offset+m.end("term")),
                             "interval_bound")
                        for d in by_fact[f["parent_fact_id"]]:
                            if d["role"]=="时间" and scope.span(d)==scope.span(act["clause"]):
                                scope.decide(d,scope.EXCLUDE,"separate_interval")
                if reason=="explicit_prohibition":
                    ev.check(not f["fact"]["recipients"],"Consequence party on a prohibition")
            for f in current:
                act=f["action"]
                local=by_fact[f["fact_id"]]
                if (f.get("violation") or any(d["reason"]=="separate_interval" for d in local)
                        or (act["action_id"] in changed and local)):
                    groups=[g for g in data["role_groups"] if g["action_id"]==act["action_id"]]
                    rebind(f,local,idx,seg,groups)
                if f["fact"]["kind"]=="后果":
                    data["consequences"].append(event_record(f,local,idx,seg))
    data["facts"]=[f for job,_ in plan for f in by_job[job["job_id"]]]
    data["role_decisions"]=[d for f in data["facts"] for d in by_fact[f["fact_id"]]]
    ev.check(all(data["spans"].get(k,s)==s for k,s in idx.spans.items()),"Inconsistent source")
    data["spans"].update(idx.spans)
    return data


def build(plan,base,records):
    return normalize(plan,previous.build(plan,base,records))


def preview(plan,bundle):
    result=roles.preview(plan,bundle)
    for aid,node in result["action_nodes"].items():
        a=result["actions"][aid]
        if (a["modal"] or {}).get("text")=="不准":
            next(n for n in result["graph"]["nodes"] if n["node_id"]==node)["attributes"].update(
                kind="prohibition",modality="must_not")
    result["consequences"]=[e for e in bundle["consequences"] if e["action_id"] in result["action_nodes"]]
    return result
