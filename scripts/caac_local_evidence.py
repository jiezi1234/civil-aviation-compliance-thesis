"""Source-checked recovery over frozen action and role passes. No model or label access."""
from collections import Counter,defaultdict
from copy import deepcopy
import re

import caac_link_isolation as isolation
import caac_quote_locator as loc
import caac_main_actions as ma

VERSION="evidence-v11"
al,scope,roles=ma.prev.actions,ma.prev.scope,ma.prev.roles
check,aid,head,span=ma.ev.check,ma.aid,ma.head,ma.span
MISSING={"unlocated_quote","unverified_action_position"}


def role(f,term,name,reason,**extra):
    return dict(term,slot=None,target=f["target"],action_id=aid(f),role=name,origin="local_evidence",
                host_type="action",candidate=None,status=scope.APPLY,reason=reason) | extra


def local_range(seg,f,peers):
    """Two adjacent, attested spatial qualifiers, followed by a single chain of actions."""
    raw=f["fact"]
    proof=raw["source_span"]
    chain=sorted([v for v in peers if v["fact"].get("source_span")==proof],key=lambda v:head(v)["start"])
    if not chain or not loc.digestible(seg,dict(proof,text=raw["quote"])):
        return None
    first=head(chain[0])["start"]
    prefix=loc.piece(seg,proof["start"],first)["text"]
    m=re.fullmatch(r"(?:应当|必须|可以)("+loc.SCOPE.pattern+r")",prefix)
    if not m or loc.SWITCH.search(m[1]) or re.search(r"除外|如果|或者|[、；;]",m[1]):
        return None
    a=proof["start"]+m.start(1)
    b=a+re.search(r"[，,]",m[1]).start()
    pairs=[[a,b],[b+1,first]]
    for x,y in pairs:
        value=loc.piece(seg,x,y)["text"]
        if raw["qualifiers"].count(value)!=1:
            return None
        source=f["field_support"].get("qualifiers[%s]"%raw["qualifiers"].index(value),{})
        if source.get("mode")!="literal" or source.get("locations")!=[[x,y]]:
            return None
    for prev,nxt in zip(chain,chain[1:]):
        if head(prev)["end"]>head(nxt)["start"]:
            return None
        gap=seg["text"][head(prev)["end"]-seg["start"]:head(nxt)["start"]-seg["start"]]
        if not re.fullmatch(r"(?:(?:若干|多|数|[一二三四五六七八九十\d]+)(?:个)?(?:点|处|位置|区域|样本))?"
                            r"(?:进行|实施|并|并且|及|和|、|以及|并进行)",gap):
            return None
    return role(f,loc.piece(seg,a,first),"条件","adjacent_scope",components=pairs)


def heading_roles(f,local,entry):
    for label,term in (("执行",entry["actor"]),("条件",entry["when"])):
        if not term:
            continue
        for d in local:
            if d["role"]!=label:
                continue
            if span(d)==span(term):
                if d["status"]==scope.HOLD and d["reason"]=="cross_sentence":
                    scope.decide(d,scope.APPLY,"numbered_header")
                break
        else:
            local.append(role(f,term,label,"numbered_header"))
        for d in local:
            if (d["role"]==label=="条件" and d["status"]==scope.HOLD and d["reason"]=="cross_sentence"
                    and term["start"]<d["start"]==entry["actor"]["end"] and term["end"]==d["end"]):
                scope.decide(d,scope.EXCLUDE,"covered_by_header")


def qualifier_support(seg,row,entry):
    result=[]
    for text in row["qualifiers"]:
        hits=[(key,t) for key in ("primary","header") for t in loc.literal(seg,text,entry[key])]
        if len(hits)!=1:
            return None
        result.append(hits[0])
    return result


def same_row(f,row):
    return (f["target"]==row["target"] and all(f["fact"][key]==row[key] for key in
            ("quote","focus","kind","target","qualifiers")))


class Segment(ma.Segment):
    def proof(self,term):
        return roles.checked_span(self.idx,self.seg,term)

    def rebind(self,f,local):
        groups=[g for g in self.data["role_groups"] if g["action_id"]==aid(f)]
        roles.bind(self.idx,self.seg,f,local,groups)
        before=self.data["condition_formulas"].get(aid(f),{}).get("parts",[])
        if not before:
            parts=[dict(role_id=d["role_id"],evidence_id=d["evidence_id"]) for d in local
                   if d["role"]=="条件" and d["status"]==scope.APPLY]
            if parts:
                self.data["condition_formulas"][aid(f)]=dict(logic="all" if len(parts)==1 else "unspecified",parts=parts)
        self.data["role_decisions"].extend(d for d in local if d["role_id"] not in self.known_roles)
        self.known_roles.update(d["role_id"] for d in local)

    def bind_group(self,f,local,name,values,reason):
        parent,parts,glue=values
        children=[self.proof(t) for t in parts]
        if len(parts)>1:
            uid=ma.graph.uid("role_group",aid(f),name,span(parent))
            parent_id=self.proof(parent)
            self.data["role_groups"].append(dict(slot=None,role=name,parent=parent_id,children=children,
                connectors=glue,logic="any" if "或者" in glue or "或" in glue else "all",group_id=uid,
                action_id=aid(f),evidence_id=parent_id,member_ids=children))
        for term,cid in zip(parts,children,strict=True):
            local.append(role(f,term,name,reason,candidate=cid))

    def recover(self,f,row,location,audit):
        """Only the item is the derived continuous quote. Preserve the original reply separately."""
        entry=location["frame"]
        qualifiers=qualifier_support(self.seg,row,entry)
        if qualifiers is None:
            audit.update(state="held",reason="qualifier_ambiguous")
            return
        proof_ids={k:self.proof(entry[k]) for k in ("header","primary","number")}
        proof_ids["focus"]=self.proof(location["focus"])
        audit.update(fragments=proof_ids,prior=deepcopy(f["fact"]),old_flags=list(f["remaining"]))
        item=entry["primary"]
        f["fact"].update(quote=item["text"],source_span=dict(unit_id=f["unit_id"],body_sha256=self.seg["body_sha256"],
                        start=item["start"],end=item["end"]))
        f["support_roles"].update(primary=[proof_ids["primary"]],governing=[proof_ids["header"],proof_ids["number"]])
        f["field_support"]["focus[0]"]=dict(mode="literal",locations=[list(span(location["focus"]))],
                                           evidence_ids=[proof_ids["primary"]])
        f["evidence_ids"]=sorted(set(f["evidence_ids"]+list(proof_ids.values())))
        for i,(kind,term) in enumerate(qualifiers):
            key=f"qualifiers[{i}]"
            f["field_support"][key]=dict(mode="literal",locations=[list(span(term))],evidence_ids=[proof_ids[kind]])
            if kind=="header":
                f["links"].append(dict(field=key,rule="numbered_header",status="linked",mention_id=proof_ids["focus"],
                    source_id=proof_ids[kind],context_id=proof_ids["primary"],part_ids=[proof_ids["number"]]))
        f["action"]=ma.sc.describe(self.seg,location["position"])
        f["action"]["modal"]=entry["modal"]
        al.attach(self.idx,self.seg,f,f["action"],self.groups)
        f["remaining"]=[r for r in f["remaining"] if r not in MISSING]
        # The original role pass had no slot for this action.
        ma.prev.hold(f,"recovered_role_review")
        local=self.by_fact[f["fact_id"]]
        if loc.governs(self.seg,entry,row):
            heading_roles(f,local,entry)
            if row["recipients"]==["其"]:
                parties=loc.addressees(self.seg,entry["term"],head(f))
                if parties:
                    pronoun=loc.piece(self.seg,head(f)["end"],head(f)["end"]+1)
                    audit.update(pronoun=self.proof(pronoun),antecedent=self.proof(parties[0]))
                    f["evidence_ids"]=sorted(set(f["evidence_ids"]+[audit["pronoun"],audit["antecedent"]]))
                    self.bind_group(f,local,"接收",parties,"adjacent_request")
            docs=loc.materials(self.seg,entry,head(f),row)
            if docs:
                self.bind_group(f,local,"材料",docs,"numbered_materials")
            if head(f)["text"] in ("询问","约谈") and len(row["recipients"])==1:
                obj=loc.literal(self.seg,row["recipients"][0],entry["term"])
                if len(obj)==1 and obj[0]["start"]==head(f)["end"]:
                    local.append(role(f,obj[0],"对象","direct_object"))
        else:
            ma.prev.hold(f,"header_actor_unconfirmed")
        self.rebind(f,local)
        audit.update(action_id=aid(f),state="recovered")
        self.record(f,"recover","numbered_evidence",entry["header"])

    def archive_commands(self,recovered):
        proposals={}
        for f,entry,audit in recovered:
            for outer,inner in loc.inner_actions(self.seg,entry["term"]):
                if head(f)!=inner:
                    continue
                parents=[p for p,item,_ in recovered if item==entry and head(p)==outer and
                         "header_actor_unconfirmed" not in p["remaining"]]
                if len(parents)!=1 or audit["prior"]["actors"] not in (["其"],["上述人员"],["当事人"],["有关单位"]):
                    continue
                parent=parents[0]
                actor=audit["prior"]["actors"][0]
                tail=entry["term"]["text"][outer["end"]-entry["term"]["start"]:]
                if not tail.startswith(actor):
                    continue
                content=loc.piece(self.seg,outer["end"],entry["term"]["end"])
                parent["action"]["command_content"]=content
                al.attach(self.idx,self.seg,parent,parent["action"],self.groups)
                proposals[aid(f)]=(f,"dependent",entry["term"],[parent])
                audit.update(state="embedded",parent_fact_id=parent["fact_id"])
        self.suppress(proposals)

    def update_existing(self,record,parts,resolved):
        for f in self.active():
            flags=set(f["remaining"])|set(f["action"]["warnings"])
            if (not flags.intersection(resolved) or not f["remaining"] or f["status"]!="hold"
                    or aid(f) in self.data["condition_formulas"]):
                continue
            rows=record["rounds"][-1]["rows"]
            if not 0<=f["index"]<len(rows):
                continue
            row=rows[f["index"]]
            if not same_row(f,row):
                continue
            where=loc.locate(self.seg,row,record["candidates"],parts)
            entry=where.get("frame")
            if not entry or where["focus"]!=head(f) or not loc.governs(self.seg,entry,row):
                continue
            local=self.by_fact[f["fact_id"]]
            heading_roles(f,local,entry)
            cleared=sorted(flags.intersection(resolved))
            self.data["cleared_selectors"].append(dict(sample_id=self.sid,fact_id=f["fact_id"],
                flags=cleared,proofs=[resolved[k] for k in cleared],prior_state=deepcopy(f.get("prior_role_state"))))
            f["action"]["modal"]=entry["modal"]
            al.attach(self.idx,self.seg,f,f["action"],self.groups)
            f["action"]["warnings"]=[x for x in f["action"]["warnings"] if x not in cleared]
            f["remaining"]=[x for x in f["remaining"] if x not in cleared]
            if not f["remaining"] and not f["action"]["warnings"]:
                if (any(d["status"]==scope.HOLD for d in local) or not all(
                        any(d["role"]==key and span(d)==span(term) and d["status"]==scope.APPLY for d in local)
                        for key,term in (("执行",entry["actor"]),("条件",entry["when"])) if term)):
                    ma.prev.hold(f,"uncertain_header_scope")
                else:
                    f["status"]="direct"
            self.rebind(f,local)

    def locate_held(self,record):
        pending=[f for f in self.rows if not f.get("action") and f["status"]=="hold" and
                 "unverified_action_position" in f["remaining"]]
        if not pending:
            return
        al.inventory(self.job,record)
        rows=record["rounds"][-1]["rows"]
        parts=list(loc.frames(self.seg))
        attempts=[]
        for f in pending:
            audit=dict(sample_id=self.sid,fact_id=f["fact_id"],target=self.key,index=f["index"],state="held",
                       focus=f["fact"]["focus"])
            self.data["location_audit"].append(audit)
            if not 0<=f["index"]<len(rows) or not same_row(f,rows[f["index"]]):
                audit.update(reason="changed_row")
                continue
            row=rows[f["index"]]
            audit.update(cid=row.get("cid",""),original_quote=row["quote"])
            selector=record["candidates"].get(audit["cid"])
            if selector and selector["target"]==self.key:
                audit["selector"]=ma.sc.evidence(self.seg,selector["a"],selector["b"])
                check(audit["selector"]["text"]==selector["word"],"Changed selector text")
            where=loc.locate(self.seg,row,record["candidates"],parts)
            if where["state"]!="located":
                audit.update(where)
                continue
            if (where["method"]!="heading_item" or "source_span" in f["fact"] or
                    row["kind"]!="要求" or row.get("branch") or any(row.get(k)!=v for k,v in f["fact"].items())):
                audit.update(reason="manual_reconciliation")
                continue
            audit.update(method=where["method"])
            attempts.append((f,row,where,audit))
        counts=Counter(span(head(f)) for f in self.active())
        counts.update(span(w["focus"]) for _,_,w,_ in attempts)
        recovered=[]
        resolved={}
        for f,row,where,audit in attempts:
            if counts[span(where["focus"])]!=1:
                audit.update(reason="duplicate_anchor")
                continue
            self.recover(f,row,where,audit)
            if audit["state"]=="recovered":
                recovered.append((f,where["frame"],audit))
        self.archive_commands(recovered)
        for f,entry,audit in recovered:
            cid=audit["cid"]
            if cid and (audit["state"]=="embedded" or "header_actor_unconfirmed" not in f["remaining"]):
                resolved["unresolved:"+cid]=dict(fact_id=f["fact_id"],focus_id=audit["fragments"]["focus"])
        if resolved:
            self.update_existing(record,parts,resolved)

    def partial_roles(self,audit):
        """Restore only independent support. Preserve original slots, even if others are unusable."""
        if not audit or audit["state"]!="partial":
            return
        by_slot=defaultdict(list)
        for v in audit["entries"]:
            if type(v.get("slot")) is int:
                by_slot[v["slot"]].append(v)
        slots={s["fact_id"]:(i,s) for i,s in audit["slots"].items() if s["target"]==self.key}
        for f in self.active():
            if f["fact_id"] not in slots:
                ma.prev.hold(f,"partial_role_no_slot")
                continue
            i,h=slots[f["fact_id"]]
            if aid(f)!=h["action_id"] or head(f)["text"]!=h["verb"] or span(head(f))!=span(h):
                ma.prev.hold(f,"partial_role_changed")
                continue
            local=self.by_fact[f["fact_id"]]
            rejected=[v for v in by_slot[i] if v["status"]!="eligible"]
            uncertain=any(v["reason"] in ("pending","role_conflict") or v.get("role")=="例外" for v in rejected)
            if not uncertain and not local and aid(f) not in self.data["condition_formulas"]:
                condition=local_range(self.seg,f,self.active())
                if condition:
                    local.append(condition)
                    self.rebind(f,local)
            support=[d for d in local if d["status"]==scope.APPLY]
            for v in by_slot[i]:
                if v["status"]=="eligible":
                    hits=[d for d in support if d["role"]==v["role"] and span(d)==span(v["edge"])]
                    v["decision"]="applied" if hits else "not_applied"
                    v["role_ids"]=[d["role_id"] for d in hits]
            if uncertain or not support or any(d["status"]==scope.HOLD for d in local):
                ma.prev.hold(f,"partial_role_unconfirmed")
            audit.setdefault("outcomes",[]).append(dict(slot=i,action_id=aid(f),fact_id=f["fact_id"],
                status=f["status"],remaining=list(f["remaining"]),supports=[
                    dict(role_id=d["role_id"],role=d["role"],reason=d["reason"],evidence_id=d["evidence_id"])
                    for d in support]))


def build(plan,base,action_records,role_records,ledger):
    """Read the existing ledgers before changing any positions or action slots."""
    plan=list(plan)
    records={r["sample_id"]:r for r in action_records}
    check(len(records)==len(plan)==len(action_records) and all(
        records.get(sid,{}).get("job_id")==job["job_id"] for job,sid in plan),"Wrong action record")
    clean,audits=isolation.prepare(plan,base,role_records,ledger)
    data=ma.build(plan,base,clean)
    data.update(version=VERSION,location_audit=[],link_audit=audits,cleared_selectors=[])
    idx=ma.ev.Index(al.source_rows(plan))
    known={d["role_id"] for d in data["role_decisions"]}
    for job,sid in plan:
        for key,seg in ma.prev.p.targets(job).items():
            idx.bind(seg)
            segment=Segment(data,job,sid,key,seg,idx,data["structures"][job["job_id"]][key])
            segment.known_roles=known
            segment.partial_roles(audits.get(sid))
            segment.locate_held(records[sid])
    for audit in audits.values():
        if "slots" in audit:
            audit["slots"]={str(k):v for k,v in audit["slots"].items()}
    check(all(data["spans"].get(k,v)==v for k,v in idx.spans.items()),"Conflicting evidence")
    data["spans"].update(idx.spans)
    return data


def preview(plan,bundle):
    check(bundle["version"]==VERSION,"Wrong evidence version")
    return ma.preview(plan,bundle)
