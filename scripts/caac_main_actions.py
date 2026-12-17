"""Apply clause structure to event evidence. Keeps the old bundle and all source quotes immutable."""
from collections import defaultdict
from copy import deepcopy
import re

import caac_clause_structure as parser
import caac_shared_scope as prior

prev,sc,ev,graph=prior.prev,prior.sc,prior.ev,prior.graph
aid,head,span=prior.aid,prior.head,prior.span
inside=parser.within
VERSION="structure-v10"
REASONS=dict(sanction_choice="裁量处置共享处罚宾语",warning="取警告本身作处置动作",
             compound="保留连续办理动词",nominal_subject="情态词前的名词性主语与实施动作分开",
             bound="保留数量比较的否定极性",exemption="分开豁免词与动作",object_boundary="并列动宾分离",
             explicit_permission="补明示许可",parallel_content="补并列内容要求",parallel_guarantee="补并列保障要求",
             content_head="内容清单的总领动作",fine="金额前的处置动词",condition_item="触发条件内部动词",
             content_item="清单所列内容",dependent="被推荐或要求的事项",header_group="按总领句绑定完整条件组",
             catalogue="经评估等程序后的名录状态变化",format_tail="编码规则中的后续格式约束")


def source_term(seg,t):
    x,y=span(t)
    if not (seg["start"]<=x<y<=seg["end"] and seg["text"][x-seg["start"]:y-seg["start"]]==t["text"]):
        raise ValueError("Invalid structural evidence")
    return t


def new_fact(job,sid,key,seg,idx,anchor,index):
    evidence=anchor["evidence"]
    proof=idx.add(seg,span(evidence))
    quote=dict(unit_id=seg["unit_id"],body_sha256=seg["body_sha256"],start=evidence["start"],end=evidence["end"])
    fact=dict(kind=anchor["kind"],target=key,focus=anchor["focus"]["text"],quote=evidence["text"],
              uncertain="结构规则补出，待复核",source_span=quote,**{k:[] for k in prev.p.LISTS})
    return dict(job_id=job["job_id"],sample_id=sid,index=index,target=key,source_route="structure",
                review_status="pending",source_flags=["rule_only"],fact=fact,unit_id=seg["unit_id"],
                doc_version_id=seg["doc_version_id"],fact_id=graph.uid("structure_fact",job["job_id"],key,anchor["focus"]),
                status="hold",remaining=["new_action_role_review"],support_roles=dict(primary=[proof]),
                evidence_ids=[proof],scope_evidence=[],role_ids=[],candidate_roles={},links=[],field_support={})


def detail(seg,anchor,branch=None):
    w=anchor["focus"]
    pos=dict(a=w["start"]-seg["start"],b=w["end"]-seg["start"],word=w["text"],branch=branch)
    act=sc.describe(seg,pos)
    if "modal" in anchor:
        act["modal"]=anchor["modal"]
    if "amount" in anchor:
        act.update(threshold=anchor["amount"],comparison_basis=anchor["basis"]["text"])
    if anchor["rule"] in ("bound","sanction_choice","exemption"):
        act["expression"]=anchor["evidence"]
    if anchor["rule"]=="warning":
        act["action_code"]="WARN"
    return act


class Segment:
    def __init__(self,data,job,sid,key,seg,idx,structure):
        self.data,self.job,self.sid,self.key,self.seg,self.idx=data,job,sid,key,seg,idx
        self.structure=structure
        self.groups=data["groups"]
        self.rows=[f for f in data["facts"] if f["job_id"]==job["job_id"] and f["target"]==key
                   and f["status"]!="quarantine"]
        self.by_fact=defaultdict(list)
        for d in data["role_decisions"]:
            self.by_fact[d["fact_id"]].append(d)
        self.changed=set()
        self.ids={}
        self.revised={}
        self.extra=defaultdict(set)
        self.off=seg["start"]

    def active(self):
        return [f for f in self.rows if f.get("action")]

    def record(self,f,op,rule,support,old=None,parents=()):
        fact=f["fact"]
        proof=self.idx.add(self.seg,span(source_term(self.seg,support)))
        self.extra[f["fact_id"]].add(proof)
        self.data["structure_changes"].append(dict(sample_id=self.sid,fact_id=f["fact_id"],op=op,rule=rule,
            action_id=aid(f),kind=fact["kind"],focus=head(f),previous=old,evidence_id=proof,
            parents=[p["fact_id"] for p in parents]))

    def revise(self,anchor):
        w,rule=anchor["focus"],anchor["rule"]
        source=anchor.get("source",anchor["evidence"])
        if rule in ("sanction_choice","parallel_content","explicit_permission","parallel_guarantee","content_head",
                    "format_tail","catalogue"):
            source=w
        # Match only a whole predicate within this anchored construction.
        candidates=[f for f in self.active() if inside(source,head(f)) or inside(head(f),w)]
        if rule=="exemption" and not candidates:
            candidates=[f for f in self.rows if not f.get("action") and f["fact"]["kind"]=="其他" and
                        f["fact"]["focus"]==source["text"] and f["fact"].get("source_span") and
                        inside(f["fact"]["source_span"],source)]
        if len(candidates)>1:
            for f in candidates:
                prev.hold(f,"overlapping_structure")
            return
        if not candidates:
            if not anchor["add"]:
                return
            if any(f["fact"]["focus"]==w["text"] and not f.get("action") for f in self.rows):
                return
            frame,where=parser.part_at(self.structure["frames"],w)
            if where=="heading" and frame["kind"]=="conditions":
                anchor=dict(anchor,evidence=frame["heading"])
            index=1+max([f["index"] for f in self.data["facts"] if f["job_id"]==self.job["job_id"]]+[-1])
            f=new_fact(self.job,self.sid,self.key,self.seg,self.idx,anchor,index)
            self.data["facts"].append(f)
            self.rows.append(f)
        else:
            f=candidates[0]
            if not f["fact"].get("source_span") or not inside(f["fact"]["source_span"],w):
                prev.hold(f,"structure_outside_quote")
                return
        old=f.get("action")
        orig=f["fact"]
        kind=anchor["kind"] or orig["kind"]
        if old:
            if rule=="nominal_subject" and head(f)!=anchor["source"]:
                return
            if rule=="compound" and not inside(w,head(f)):
                return
            if rule=="warning" and orig["kind"]!="后果":
                return
            if rule=="bound" and head(f)["text"] not in (w["text"],w["text"][1:]):
                return
            if rule=="sanction_choice" and head(f)!=w:
                return
            if head(f)==w and kind==orig["kind"] and (rule!="bound" or old.get("threshold")==anchor["amount"]):
                return
            if rule=="catalogue" and (orig["actors"] or orig["recipients"] or
                                any(d["role"] in ("执行","接收","被处理") for d in self.by_fact[f["fact_id"]])):
                prev.hold(f,"uncertain_catalogue_subject")
                return
            if old["branch"] or (self.by_fact[f["fact_id"]] and orig["kind"]!=kind and rule!="catalogue"):
                prev.hold(f,"structural_kind_review")
                return
        previous=dict(action_id=aid(f),focus=head(f),kind=orig["kind"]) if old else None
        act=detail(self.seg,anchor)
        if old:
            act["warnings"]=list(old["warnings"])
            act["group_ids"]=list(old["group_ids"])
            self.ids[aid(f)]=act["action_id"]
        if rule=="exemption":
            prev.hold(f,"exemption_modality_review")
        if rule=="catalogue":
            prev.hold(f,"catalogue_kind_review")
        f["action"]=act
        orig.update(focus=w["text"],kind=kind)
        f["field_support"]["focus[0]"]=dict(mode="literal",locations=[list(span(w))],
            evidence_ids=list(f["support_roles"]["primary"]))
        self.changed.add(f["fact_id"])
        self.revised[f["fact_id"]]=anchor
        self.record(f,"replace" if candidates else "add",rule,anchor["evidence"],previous)

    def remap(self):
        """Re-key all incident edges after a change of predicate span."""
        mapping=self.ids
        if not mapping:
            return
        for g in list(self.groups.values()):
            if not mapping.keys()&set(g["members"]):
                continue
            old=g["group_id"]
            g["members"]=[mapping.get(x,x) for x in g["members"]]
            gid=graph.uid("group",g["axis"],g["members"],g["logic"],g["connectors"],g["alternatives"])
            g["group_id"]=gid
            del self.groups[old]
            self.groups[gid]=g
            for f in self.active():
                keys=f["action"]["group_ids"]
                if old in keys:
                    keys[keys.index(old)]=gid
            for form in self.data["condition_formulas"].values():
                for part in form["parts"]:
                    if part.get("group_id")==old:
                        part["group_id"]=gid
        role_groups={}
        for g in self.data["role_groups"]:
            if g["action_id"] in mapping:
                g["action_id"]=mapping[g["action_id"]]
                k=g["group_id"]
                g["group_id"]=role_groups[k]=graph.uid("role_group",g["action_id"],k)
        for d in self.data["role_decisions"]+self.data["scope_changes"]:
            for k in ("action_id","from_action"):
                if d.get(k) in mapping:
                    d[k]=mapping[d[k]]
            if d.get("group_id") in role_groups:
                d["group_id"]=role_groups[d["group_id"]]
        for k,m in mapping.items():
            if k in self.data["condition_formulas"]:
                self.data["condition_formulas"][m]=self.data["condition_formulas"].pop(k)

    def suppress(self,proposals):
        """Archive nested predicates with their evidence, never delete their raw quotes."""
        ids=set(proposals)
        while True:
            partial=set()
            for g in self.groups.values():
                members=set(g["members"])
                if members&ids and members-ids:
                    partial.update(members&ids)
            if not partial:
                break
            for k in partial:
                prev.hold(proposals[k][0],"mixed_structure")
            ids-=partial
        if not ids:
            return
        history=self.data["structural_context"]
        for k in sorted(ids):
            f,rule,support,parents=proposals[k]
            self.record(f,"embedded",rule,support,parents=parents)
            history.append(dict(fact=f,role_decisions=self.by_fact[f["fact_id"]],
                groups=[self.groups[x] for x in f["action"]["group_ids"]],
                role_groups=[g for g in self.data["role_groups"] if g["action_id"]==k],
                formula=self.data["condition_formulas"].pop(k,None),
                scope_changes=[d for d in self.data["scope_changes"] if d["action_id"]==k]))
            self.rows.remove(f)
            self.data["facts"].remove(f)
        for k in [k for k,g in self.groups.items() if ids&set(g["members"])]:
            del self.groups[k]
        for key in ("scope_changes","role_groups","role_decisions"):
            self.data[key]=[d for d in self.data[key] if d["action_id"] not in ids]
        for d in self.data["role_decisions"]+self.data["scope_changes"]:
            if d.get("from_action") in ids:
                d["prior_from_action"]=d.pop("from_action")
                dst=next(f for f in self.data["facts"] if f.get("action") and aid(f)==d["action_id"])
                prev.hold(dst,"structural_context_source")

    def governors(self,frame):
        cue=frame.get("cue")
        return sorted([f for f in self.active() if inside(frame["heading"],head(f)) and
                       (not cue or head(f)["start"]>=cue["end"])],key=lambda f:span(head(f)))

    def nested(self):
        proposals={}
        for frame in self.structure["frames"]:
            kind=frame["kind"]
            if kind=="duties":
                continue
            parents=self.governors(frame)
            for f in self.active():
                if not inside(frame["body"],head(f)):
                    continue
                item=next((i for i in frame["items"] if inside(i["term"],head(f))),None)
                if (not item or not parents or kind not in ("conditions","content") or
                    kind=="conditions" and frame["logic"]=="unresolved"):
                    prev.hold(f,"unresolved_list_function")
                    continue
                t=item["term"]["text"]
                if re.search(r"(?:^|[，,])(?:另由|改由|但|应当|必须|不得)|[，,][^，,]{1,12}(?:应当|必须|不得)",t):
                    prev.hold(f,"nested_duty_review")
                    for p in parents:
                        prev.hold(p,"nested_duty_review")
                    continue
                proposals[aid(f)]=(f,"condition_item" if kind=="conditions" else "content_item",
                                   item["term"],parents)
        for link in self.structure["embedded"]:
            outer=[f for f in self.active() if head(f)==link["outer"] and aid(f) not in proposals]
            if len(outer)!=1 or not inside(outer[0]["fact"]["source_span"],link["evidence"]):
                continue
            for f in self.active():
                if head(f)==link["inner"] and aid(f) not in proposals:
                    proposals[aid(f)]=(f,"dependent",link["evidence"],outer)
        self.suppress(proposals)

    def conditions(self,frame,target):
        governed=self.governors(frame)
        if frame["cue"] and frame["kind"] in ("uncertain","unknown"):
            for f in governed:
                prev.hold(f,"unresolved_list_binding")
        if not governed or frame["kind"]!="conditions":
            return
        terms=[i["term"] for i in frame["items"]]
        cue=frame["cue"]
        ids=[aid(f) for f in governed]
        old={k:self.groups[k] for f in governed for k in f["action"]["group_ids"]
             if self.groups[k]["axis"]=="conditions"}
        if old and all(g.get("member_evidence") and g["alternatives"]==terms and
                       g["logic"]==frame["logic"] for g in old.values()) and set(ids)=={
                           a for g in old.values() for a in g["members"]}:
            return
        valid=frame["logic"] in ("any","all") and len(terms)>=2 and len(old)<=1
        for g in old.values():
            valid &= (set(g["members"])==set(ids) and g["logic"] in ("unresolved",frame["logic"]) and
                      len(g["alternatives"])==len(terms) and all(
                         inside(a,t) and a["end"]==t["end"] and a["start"]>=i["number"]["start"] and
                         source_term(self.seg,a)==a
                         for a,t,i in zip(g["alternatives"],terms,frame["items"])))
        choices=parser.CHOICE.search(frame["heading"]["text"])
        if choices:
            words=re.split(r"、|或者|或",choices["verbs"])
            valid &= words==[head(f)["text"] for f in governed] and len(set(words))==len(words)
        if len(ids)>1:
            parallel=any(g["axis"]=="actions" and g["logic"] in ("any","all","permitted") and
                         set(g["members"])==set(ids) for g in self.groups.values())
            pieces=[self.seg["text"][head(a)["end"]-self.off:head(b)["start"]-self.off]
                    for a,b in zip(governed,governed[1:])]
            escalation=(all(f["fact"]["kind"]=="后果" for f in governed) and
                        all(re.fullmatch(r"[^。；;\n]{0,30}[；;]\s*"+parser.ESCALATION.pattern,piece)
                            for piece in pieces))
            if not (choices or parallel or escalation):
                valid=False
        if (not valid or any(inside(frame["body"],head(f)) for f in self.active()) or
            any(a in target.unreviewed for a in ids)):
            for f in governed:
                prev.hold(f,"unresolved_list_binding")
            return
        for k in old:
            del self.groups[k]
            for f in governed:
                f["action"]["group_ids"].remove(k)
        # The condition operator and the operator between dispositions are different axes.
        if choices and len(ids)>1 and not any(g["axis"]=="actions" and set(g["members"])==set(ids)
                                              for g in self.groups.values()):
            connectors=[target.at(head(a)["end"],head(b)["start"]) for a,b in zip(governed,governed[1:])]
            logic="any" if any("或" in c["text"] for c in connectors) else "unresolved"
            key=graph.uid("structure_actions",ids,logic,connectors)
            self.groups[key]=dict(group_id=key,axis="actions",logic=logic,members=ids,
                                  connectors=connectors,alternatives=[])
            for f in governed:
                f["action"]["group_ids"].append(key)
                if logic=="unresolved":
                    prev.hold(f,"ambiguous_logic")
        for f in governed:
            anchor=self.revised.get(f["fact_id"],{})
            for d in target.active(f,"条件"):
                if ((inside(d,cue) and d["end"]==cue["end"]) or inside(cue,d) or
                        (anchor.get("rule")=="catalogue" and d["end"]==cue["start"]) or
                        any(inside(t,d) and span(t)!=span(d) for t in terms)):
                    target.drop(f,d,"header_group")
            if anchor.get("rule")=="catalogue":
                target.add(f,"条件",anchor["gate"],"catalogue",support=[cue])
                target.add(f,"材料",anchor["book"],"catalogue",support=[cue])
            if (frame.get("affected") and f["fact"]["kind"]=="后果" and
                    len(target.active(f,"执行"))==1 and head(f)["text"] in ("限制","限缩","暂停受理","停止受理")):
                parties=target.active(f,"被处理")
                if (len(parties)==1 and parties[0]["text"]=="其" and not parties[0].get("group_id")
                        and parties[0]["start"]==head(f)["end"]):
                    target.drop(f,parties[0],"header_group")
                    target.add(f,"被处理",frame["affected"],"header_group",support=[cue,parties[0]])
            if choices and frame.get("context"):
                ctx=frame["context"]
                for role,key in [("执行","agency"),("被处理","party"),("条件","prior")]:
                    if not target.active(f,role):
                        target.add(f,role,ctx[key],"header_group",support=[cue])
            # An escalation needs its own literal guard. Never transfer it to the base penalty.
            prefix=target.text(cue["end"],head(f)["start"])
            last=max(prefix.rfind("；"),prefix.rfind(";"))
            if last>=0 and (m:=parser.ESCALATION.fullmatch(prefix[last+1:].lstrip())):
                a=head(f)["start"]-len(m[0])
                target.add(f,"条件",target.at(a,head(f)["start"]-1),"header_group",support=[cue])
            self.record(f,"bind","header_group",frame["heading"])
            if f["status"]=="hold":
                prev.hold(f,"structure_role_review")
        gid=target.install(governed,frame["logic"],terms,[cue],"numbered_trigger")
        self.groups[gid]["number_evidence"]=[target.proof(x["number"]) for x in frame["items"]]
        self.groups[gid]["previous_groups"]=list(old)
        self.groups[gid]["structural_binding"]=True
        for f in governed:
            if aid(f) in target.complete:
                for d in target.rows[aid(f)]:
                    if (d["role"]=="条件" and d["status"]==prior.roles.HOLD and d["reason"]=="cross_sentence"
                            and any(inside(t,d) and span(t)!=span(d) for t in terms)):
                        d["prior_decision"]=dict(status=d["status"],reason=d["reason"])
                        prior.roles.decide(d,prior.roles.EXCLUDE,"covered_by_structural_item")
            if any(d["status"]==prior.roles.HOLD for d in target.rows[aid(f)]):
                prev.hold(f,"structure_role_review")

    def run(self):
        for f in self.active():
            prev.roles.checked_span(self.idx,self.seg,head(f))
            for d in self.by_fact[f["fact_id"]]:
                ev.check(d["action_id"]==aid(f) and d["target"]==self.key and
                         prev.roles.checked_span(self.idx,self.seg,d)==d["evidence_id"],"Wrong role evidence")
        for anchor in self.structure["anchors"]:
            self.revise(anchor)
        self.remap()
        self.nested()
        target=prior.Target(self.seg,self.active(),self.by_fact,self.data,self.idx)
        for f in self.active():
            anchor=self.revised.get(f["fact_id"],{})
            if anchor.get("rule")=="warning":
                # A name embedded in the title of a permit is not the grammatical
                # subject of the violation. Require the exact earlier alternative.
                parties=target.active(f,"被处理")
                triggers=target.active(f,"条件")
                if len(parties)==len(triggers)==1 and not parties[0].get("group_id"):
                    d,c=parties[0],triggers[0]
                    options=[x for x in target.rows[aid(f)] if x["role"]=="被处理" and
                             x["status"]==prior.roles.EXCLUDE and x["reason"]=="duplicate_or_other_occurrence"
                             and x["text"]==d["text"] and x["start"]==c["start"] and not x.get("group_id")]
                    if (len(options)==1 and inside(c,d) and d["start"]>c["start"] and
                        re.match(r"(?:批准证书|许可证|合格证|登记证)",target.text(d["end"],c["end"])) and
                        re.match(r"(?:涂改|倒卖|伪造|出借|出租|转让|未按|违反)",target.text(options[0]["end"],c["end"]))):
                        x=options[0]
                        target.drop(f,d,"subject_in_trigger")
                        x["prior_decision"]=dict(status=x["status"],reason=x["reason"])
                        prior.roles.decide(x,prior.roles.APPLY,"subject_in_trigger")
                        target.note(f,x,"subject_in_trigger","apply",support=[c])
            if anchor.get("rule")=="bound":
                # A possessive before a numeric property identifies an owner, not an action performer.
                for d in target.active(f,"执行"):
                    if (inside(anchor["basis"],d) and not d.get("group_id") and
                            re.fullmatch(r"的[^，,；。]{1,15}",target.text(d["end"],anchor["basis"]["end"]))):
                        target.drop(f,d,"property_owner")
        for frame in self.structure["frames"]:
            self.conditions(frame,target)
        # Only roles on actually changed predicates may need re-keying.
        for f in self.active():
            fact_id=f["fact_id"]
            if fact_id not in self.changed and aid(f) not in target.changed:
                continue
            seg=self.seg
            prev.actions.attach(self.idx,seg,f,f["action"],self.groups)
            if self.by_fact[fact_id]:
                target.changed.add(aid(f))
            if aid(f) in target.changed:
                self.data["condition_formulas"].pop(aid(f),None)
                target.finalize(f)
                form=self.data["condition_formulas"].get(aid(f))
                if form and len(form["parts"])>1 and any(self.groups[g].get("structural_binding")
                                                        for g in f["action"]["group_ids"]):
                    # Only affirmed common premises and the local severity guard conjoin the list.
                    ordinary=[self.idx.spans[x["evidence_id"]]["quote"] for x in form["parts"] if "role_id" in x]
                    known={ctx["prior"]["text"] for frame in self.structure["frames"]
                           if (ctx:=frame.get("context"))}
                    if all(t in known or parser.ESCALATION.fullmatch(t+"，") for t in ordinary):
                        form["logic"]="all"
            f["evidence_ids"]=sorted(set(f["evidence_ids"])|self.extra[fact_id])
            if f["action"]["warnings"]:
                prev.hold(f,"structural_action_review")
        by_fact=self.by_fact
        self.data["role_decisions"]=[d for f in self.data["facts"] for d in by_fact[f["fact_id"]]]
        self.data["consequences"]=[x for x in self.data["consequences"] if
            not (x["sample_id"]==self.sid and x["unit_id"]==self.seg["unit_id"] and
                 x["fact_id"] in {f["fact_id"] for f in self.rows} | {r["fact"]["fact_id"] for r in
                 self.data["structural_context"]})]
        for f in self.active():
            if f["fact"]["kind"]=="后果":
                record=prev.event_record(f,self.by_fact[f["fact_id"]],self.idx,self.seg)
                if head(f)["text"] in ("从轻","减轻","免于","免予","不予","从重"):
                    record["category"]="裁量"
                    record["treatment"]=head(f)["text"]
                self.data["consequences"].append(record)


def normalize(plan,original):
    ev.check(original["version"]==prior.VERSION,"Expected a version 8 scope bundle")
    data=deepcopy(original)
    data.update(version=VERSION,structure_changes=[],structural_context=[],structures=parser.compile_plan(plan))
    idx=ev.Index(prev.actions.source_rows(plan))
    jobs={job["job_id"]:(job,sid) for job,sid in plan}
    for f in data["facts"]:
        ev.check(f["job_id"] in jobs and jobs[f["job_id"]][1]==f["sample_id"] and
                 f["review_status"]=="pending","Foreign fact")
        if f["status"]!="quarantine":
            job=jobs[f["job_id"]][0]
            seg=prev.p.targets(job)[f["target"]]
            ev.check((seg["unit_id"],seg["doc_version_id"])==(f["unit_id"],f["doc_version_id"]),"Wrong unit")
    for job,sid in plan:
        for key,seg in prev.p.targets(job).items():
            idx.bind(seg)
            structure=data["structures"][job["job_id"]][key]
            local=Segment(data,job,sid,key,seg,idx,structure)
            if not local.rows or any("unavailable_role_pass" in f["remaining"] for f in local.rows):
                continue
            local.run()
    ev.check(all(data["spans"].get(k,x)==x for k,x in idx.spans.items()),"Changed evidence")
    data["spans"].update(idx.spans)
    return data


def build(plan,base,records):
    """Live pipeline entry with the same failure policy as the third validation.

    Unlocated quotes have no action slots. Leave them out of the role pass and
    restore them unchanged before event normalization. Never invent a span.
    """
    plan=list(plan)
    records=list(records)
    jobs={job["job_id"]:sid for job,sid in plan}
    ev.check(len(plan)==len(jobs)==len(set(jobs.values())),"Duplicate jobs")
    ev.check(len(records)==len({r["sample_id"] for r in records}) and all(
        jobs.get(r["job_id"])==r["sample_id"] for r in records),"Wrong role response")
    ok={r["sample_id"]:r for r in records if r["state"]=="success" and not r["issues"]}
    accepted=[(j,s) for j,s in plan if s in ok]
    chosen=[f for f in base["facts"] if f["sample_id"] in ok]
    unlocated=[f for f in chosen if "source_span" not in f["fact"]]
    ev.check(all(not f.get("action") and f["status"] in ("hold","quarantine") for f in unlocated),
             "Unverified source on active action")
    ids={aid(f) for f in chosen if f.get("action")}
    raw=dict(base,facts=[f for f in chosen if "source_span" in f["fact"]],
             groups={k:g for k,g in base["groups"].items() if set(g["members"])<=ids})
    reviewed=prev.previous.build(accepted,raw,[ok[s] for j,s in accepted])
    index={f["fact_id"]:f for f in reviewed["facts"]}
    reviewed["facts"]=[index.get(f["fact_id"],deepcopy(f)) for f in chosen]
    bundle=prior.normalize(accepted,prev.normalize(accepted,reviewed))
    for original in base["facts"]:
        if original["sample_id"] in ok:
            continue
        f=deepcopy(original)
        if f["fact"]["kind"] in ("要求","后果"):
            for key in prev.p.LISTS[:-1]:
                f["fact"][key]=[]
            prev.hold(f,"unavailable_role_pass")
        for k in f.get("action",{}).get("group_ids",[]):
            ev.check(not ids.intersection(base["groups"][k]["members"]),"Cross-job group")
            bundle["groups"][k]=deepcopy(base["groups"][k])
        bundle["facts"].append(f)
    return normalize(plan,bundle)


def preview(plan,bundle):
    result=prior.preview(plan,bundle)
    result["structure_changes"]=[d for d in bundle["structure_changes"] if d["action_id"] in result["action_nodes"]]
    return result
