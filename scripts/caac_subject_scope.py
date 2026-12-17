"""Resolve actor, condition and exception scope on immutable v11 action positions."""
from collections import defaultdict
from copy import deepcopy
import re

import caac_local_evidence as previous
import caac_scope_patterns as pat
import caac_shared_scope as shared

VERSION="subjects-v12"
ev,events,roles,graph=shared.ev,shared.prev,shared.roles,shared.graph
aid,head,span=shared.aid,shared.head,shared.span
REASONS={
    "alias":"主体名称与简称说明分开","limit":"限额、计量依据和表内项目不充当触发条件",
    "except":"例外去掉转折词","side":"括号内单独履职的主体","qualified":"带限定语的禁止主体",
    "modifier":"定语中的推荐人不能直接承担主句责任","assurance":"措施与紧随的保障动作共用主体",
    "periodic":"同一周期性活动重新出现且未换执行者","future":"后文提及的人名或机构不作前文依据",
    "discretion":"情形限定保留根据等引导词","invitation":"邀请行为的接收方",
    "beneficiary":"并列补救动作共用明示受益方","topic":"限定对象保留中心名词",
    "switch":"新句以先前对象为主语，前一句的条件止于句界","nominal":"规范活动的名称不作触发条件",
    "reference":"前句对象在后句被明示回指","referral":"推荐或选派的对象留在动作内容中",
    "temporal":"保留时间前提，移出后接定语","followup":"同一事项的后续证明材料沿用触发条件",
    "approval":"方可只约束紧随的受批动作","common":"同一处置链共用完整违法事实",
    "agency":"连续处置共用明示执法机关","party":"定位违法事实开头的受处理方",
    "branch":"附加条件只支配本分支","priority":"末尾的优先适用例外覆盖同一处置链",
    "destination":"移送机关是接收方","branch_limit":"不沿用其他分支的条件"
}


class ScopeConflict(Exception):
    """An earlier review vetoed a proposed role. Keep the existing target unchanged."""


class Scope(shared.Target):
    def __init__(self,seg,facts,by_fact,data,idx):
        super().__init__(seg,facts,by_fact,data,idx)
        self.eligible={aid(f) for f in self.facts if not any(
            self.groups[k]["axis"]=="conditions" for k in f["action"]["group_ids"])
            and not any(g["action_id"]==aid(f) for g in data["role_groups"])}
        self.before={aid(f):dict(status=f["status"],remaining=f["remaining"].copy(),
                     fields={k:list(f["fact"][k]) for k in events.p.LISTS[:-1]}) for f in self.facts}
        self.releases={}
        self.penalties={}

    def old(self,f,name):
        return shared.applied(self.orig[aid(f)],name)

    def actor(self,f):
        rows=self.old(f,"执行")
        if len(rows)==1 and shared.explicit(rows[0]) and rows[0]["end"]<=head(f)["start"]:
            return rows[0]

    def matches(self,f,role):
        return [d for d in self.rows[aid(f)] if d["role"]==role]

    def reject(self,f,d,rule,*proof):
        # old() returns immutable snapshots. Apply the decision to the same row,
        # including when there are duplicate mentions at the same offset.
        for i,prior in enumerate(self.orig[aid(f)]):
            if d is prior:
                d=self.rows[aid(f)][i]
                break
        if d["status"]==roles.EXCLUDE:
            return
        self.note(f,d,rule,"exclude",support=proof)
        d["prior_decision"]=dict(status=d["status"],reason=d["reason"])
        d.pop("group_id",None)
        roles.decide(d,roles.EXCLUDE,rule)

    def accept(self,f,name,term,rule,*proof,source=None,endpoint=None):
        ev.check(aid(f) in self.eligible and aid(f) not in self.unreviewed,"Unreviewed role replacement")
        if source is not None:
            ev.check(source is not f and source["unit_id"]==f["unit_id"] and source["target"]==f["target"]
                     and head(source)["end"]<=head(f)["start"],"Out-of-order inheritance")
        self.proof(term)
        found=[d for d in self.matches(f,name) if span(d)==span(term)]
        if any(d["status"]==roles.APPLY for d in found):
            return
        if found:
            d=found[0]
            if d["reason"] not in ("cross_branch","cross_sentence","not_confirmed",
                                   "duplicate_or_other_occurrence","not_agent","not_delivery"):
                raise ScopeConflict(f["fact_id"],name,d["reason"])
            d["prior_decision"]=dict(status=d["status"],reason=d["reason"])
            roles.decide(d,roles.APPLY,rule)
        else:
            row=self.rows[aid(f)]
            d=previous.role(f,self.at(*span(term)),name,rule,origin="scope_rule",slot=row[0]["slot"] if row else None)
            row.append(d)
        if endpoint:
            d["endpoint"]=endpoint
        if source:
            d["from_action"]=aid(source)
        self.note(f,d,rule,"apply",source,proof)

    def local(self,f):
        h=head(f)
        for d in self.old(f,"执行"):
            m=pat.ALIAS.fullmatch(d["text"])
            if m and d["end"]<=h["start"] and re.match(pat.MODAL,self.text(d["end"],h["start"])):
                a=pat.capture(self.seg,m,"name",d["start"])
                self.reject(f,d,"alias",a)
                self.accept(f,"执行",a,"alias",d)
        for d in self.matches(f,"执行"):
            if d["status"]!=roles.HOLD or d["reason"]!="not_confirmed" or d["end"]>h["start"]:
                continue
            gap=self.text(d["end"],h["start"])
            if (not self.active(f,"执行") and pat.QUALIFIED.fullmatch(d["text"]) and not pat.STOP.search(d["text"])
                    and re.fullmatch(r"[，,]?(?:不得|禁止|严禁)",gap)
                    and not re.search(r"(?:委托|会同|但|或|与其|除|另由)",d["text"])):
                self.accept(f,"执行",d,"qualified",self.at(d["end"],h["start"]))
        for d in self.old(f,"例外"):
            m=re.fullmatch(r"但(?:是)?[，,]?([^。；;：:\n]+除外)",d["text"])
            if m:
                a=pat.capture(self.seg,m,1,d["start"])
                self.reject(f,d,"except",a)
                self.accept(f,"例外",a,"except",d)
        for d in self.old(f,"条件"):
            a,b=span(d)
            value=d["text"]
            if (h["text"] in ("承担","赔偿","支付","给付") and
                    re.fullmatch(r"(?:在[^，,；;。]{1,26}(?:限额|额度)内|按照(?:实际|直接)(?:损害|损失)|对[^，,；;。]{1,45}(?:责任限额|赔偿限额))",value)
                    and ((b<=h["start"] and not pat.CLOSE.search(self.text(b,h["start"]))) or
                         (a>h["end"] and "：" in self.text(h["end"],a) and
                          re.search(r"[（(][一二三四五六七八九十\d]+[）)]$",self.text(h["end"],a))))):
                self.reject(f,d,"limit")
            if (b<=h["start"] and re.fullmatch(r"(?:实际|具体|有关)情况",value) and a>=self.off+2 and
                    self.text(a-2,a) in ("根据","视乎","结合") and
                    re.fullmatch(r"(?:[\u4e00-\u9fff]{2,6}(?:或者|或|并|和|、))?",self.text(b,h["start"]))):
                full=self.at(a-2,b)
                if any(span(x)==span(full) for x in self.old(f,"依据")):
                    self.reject(f,d,"discretion",full)
                    self.accept(f,"条件",full,"discretion",d)
                    for q in self.active(f,"依据"):
                        if span(q)==span(full):
                            self.reject(f,q,"discretion")
            if b<=h["start"]:
                gap=self.text(b,h["start"])
                m=re.fullmatch(r"的(?:民用)?(?:航空器|飞行器|设备|车辆|船舶|无人机)",gap.split("，")[0])
                if (m and re.fullmatch(r"的[^，。；;\n]{2,10}，"+pat.MODAL,gap)
                        and re.match(r"取得|获得|持有|安装|具有|满足|符合",value)):
                    whole=self.at(a,b+len(m[0]))
                    self.reject(f,d,"topic",whole)
                    self.accept(f,"条件",whole,"topic",d)
                    self.topic_switch(f,d,whole)
                if (h["text"] in ("遵守","适用","执行") and re.fullmatch(r"[，,]"+pat.MODAL,gap)
                        and re.fullmatch(r"[^，。；;]{2,25}的(?:设定|制定|实施|管理)(?:和|及)(?:实施|执行|管理)",value)):
                    self.reject(f,d,"nominal")
                time=re.fullmatch(r"((?:实施|进行|开展|执行)[^，。；;]{1,16}时)(?:使用|采用|配备)的",value)
                if time and h["text"]=="符合" and not re.search(r"[，。；;\n]",gap):
                    self.reject(f,d,"temporal")
                    self.accept(f,"条件",pat.capture(self.seg,time,1,a),"temporal",d)
        if h["text"] in ("邀请","邀集") and not self.active(f,"接收"):
            for d in self.active(f,"对象"):
                if (d["start"]==h["end"] and pat.PARTICIPANT.fullmatch(d["text"])
                        and re.match(r"参加|参与|出席|列席",self.t[d["end"]-self.off:])):
                    self.reject(f,d,"invitation")
                    self.accept(f,"接收",d,"invitation",endpoint="invitee")
                    break

    def topic_switch(self,first,short,full):
        h=head(first)
        for f in self.facts:
            if aid(f) not in self.eligible or head(f)["start"]<=h["end"]:
                continue
            for obj in self.old(f,"对象"):
                if obj["start"]<=h["end"] or not obj["text"].startswith("该"):
                    continue
                left=self.text(h["end"],obj["start"])
                if (not left.endswith(obj["text"][1:]+"。") or left.count("。")!=1 or
                        obj["end"]>head(f)["start"] or pat.CLOSE.search(self.text(obj["end"],head(f)["start"]))):
                    continue
                for d in self.matches(f,"条件"):
                    if span(d) in (span(short),span(full)) and d["reason"]=="cross_sentence":
                        self.reject(f,d,"switch",full,obj)

    def parentheticals(self):
        for m in pat.SIDE.finditer(self.t):
            actor=pat.capture(self.seg,m,"actor",self.off)
            body=pat.capture(self.seg,m,"body",self.off)
            actions=[f for f in self.facts if roles.contains(body,head(f))]
            if (not pat.bare_chain(self.seg,*span(body),[head(f) for f in actions]) or
                    any(aid(f) not in self.eligible or aid(f) in self.unreviewed or self.active(f,"执行")
                        or f["fact"]["kind"]!="要求" for f in actions)):
                continue
            if not all(any(span(d)==span(actor) for d in self.old(f,"对象")) for f in actions):
                continue
            for f in actions:
                for d in self.active(f,"对象"):
                    if span(d)==span(actor):
                        self.reject(f,d,"side")
                self.accept(f,"执行",actor,"side",pat.capture(self.seg,m,0,self.off))

    def supporting_subject(self,left,right):
        a,b=head(left),head(right)
        actor=self.actor(left)
        if not actor or self.old(right,"执行") or left["status"]=="hold":
            return
        gap=self.text(a["end"],b["start"])
        if (a["text"] in ("采取","制定","落实","实施") and b["text"] in ("确保","保障","保证")
                and re.fullmatch(r"[^，。；;：:\n]{0,15}(?:措施|办法|方案)[，,](?:并|以)?",gap)
                and not pat.STOP.search(gap) and not re.search(r"由|但|或者",gap)):
            self.accept(right,"执行",actor,"assurance",self.at(a["end"],b["start"]),source=left)

    def referenced_subject(self,left,right):
        a,b=head(left),head(right)
        if a["text"] not in ("推荐","选派","指定","选拔","委派") or self.active(right,"执行"):
            return
        gap=self.text(a["end"],b["start"])
        m=re.fullmatch(r"([^。；;\n]+)。("+pat.REFERENCE.pattern+r")("+pat.MODAL+r")",gap)
        if not m or pat.STOP.search(m[1].split("，")[-1]):
            return
        subject=pat.capture(self.seg,m,2,a["end"])
        noun=re.sub(r"^(?:上述|前述|该)","",subject["text"])
        objects=[d for d in self.old(left,"条件") if d["start"]==a["end"] and d["text"].endswith("的"+noun)]
        if len(objects)!=1 or m[1].count(noun)!=1:
            return
        obj=objects[0]
        if aid(right) in self.unreviewed:
            # Validate the one old literal field before registering it in the role layer.
            raw=right["fact"]
            if raw["actors"]!=[subject["text"]] or any(raw[k] for k in events.p.LISTS[1:-1]):
                return
            self.unreviewed.remove(aid(right))
        self.reject(left,obj,"referral",subject)
        self.accept(left,"对象",obj,"referral",subject)
        self.accept(right,"执行",subject,"reference",obj,source=left)

    def periodic(self,f):
        if self.old(f,"执行") or not self.old(f,"时间"):
            return
        candidates=[]
        h=head(f)
        for left in self.facts:
            a=head(left)
            if left is f or a["end"]>h["start"] or left["status"]=="hold" or not self.old(left,"时间"):
                continue
            source=self.actor(left)
            if not source or not any(span(d)==span(source) and d["reason"]=="cross_sentence"
                                     for d in self.matches(f,"执行")):
                continue
            cues=pat.recurring(self.seg,a,h)
            if not cues or not all(any(span(d)==span(cue) for d in self.old(target,"时间"))
                                   for target,cue in zip((left,f),cues[:2])):
                continue
            others=[d for v in self.facts if a["end"]<=head(v)["start"]<h["start"] for d in self.old(v,"执行")]
            if not any(span(d)!=span(source) for d in others):
                candidates.append((left,source,cues))
        if len(candidates)!=1:
            return
        left,source,cues=candidates[0]
        self.accept(f,"执行",source,"periodic",*cues,source=left)
        for d in self.matches(f,"执行"):
            if d["reason"]=="cross_sentence" and d["start"]>h["end"] and d["text"]==source["text"]:
                self.reject(f,d,"future",source)
        if f["remaining"]==["actors[0]"]:
            self.releases[aid(f)]="actors[0]"

    def modifier(self,f):
        h=head(f)
        for d in self.old(f,"执行"):
            if d["end"]>=h["start"]:
                continue
            gap=self.text(d["end"],h["start"])
            if re.fullmatch(r"(?:推荐|选派|指定|评选|提名)的[^，,；;。\n]{1,12}(?:候选人|人员|名单|代表)"
                            +pat.MODAL+r"(?:[^，,。；;\n]{1,16}[，,]并)?",gap):
                self.reject(f,d,"modifier",self.at(d["end"],h["start"]))

    def beneficiaries(self,valid):
        verbs={"消除","恢复","赔礼道歉","返还","退还","赔偿","补偿","更正","补发","纠正"}
        for m in re.finditer(r"[，,]为(?P<beneficiary>受害人|当事人|申请人|被侵权人|受害者|旅客|权利人)",self.t):
            person=pat.capture(self.seg,m,"beneficiary",self.off)
            run=[f for f in valid if person["end"]<=head(f)["start"] and not
                 re.search(r"[。；;：:\n]",self.text(person["end"],head(f)["start"]))]
            if (not run or head(run[0])["start"]!=person["end"] or not self.actor(run[0])
                    or any(head(f)["text"] not in verbs or self.active(f,"接收") or
                           f["fact"]["actors"]!=run[0]["fact"]["actors"] for f in run)):
                continue
            for i,f in enumerate(run):
                if i:
                    earlier=head(run[i-1])
                    gap=self.text(earlier["end"],head(f)["start"])
                    if not re.fullmatch(r"(?:影响|名誉|荣誉)?(?:[，,、](?:并|以及)?|和|并|及)",gap):
                        break
                self.accept(f,"接收",person,"beneficiary",pat.capture(self.seg,m,0,self.off),
                            source=run[0] if i else None,endpoint="beneficiary")

    def condition_boundary(self,left,right):
        a,b=head(left),head(right)
        gap=self.text(a["end"],b["start"])
        if (a["text"]=="办理" and b["text"] in ("提供","提交","出具") and not self.old(right,"条件")
                and len(self.old(left,"条件"))==1 and not self.old(left,"执行") and self.actor(right)
                and re.fullmatch(r"。(?:托运人|申请人|经营人|承运人)应当(?:按照规定|依法|依照规定)?",gap)
                and re.match(r"(?:相关|相应|上述)(?:证明|材料|文件|证件)",self.t[b["end"]-self.off:])):
            trigger=self.old(left,"条件")[0]
            if (trigger["text"].endswith("的") and shared.explicit(trigger)
                    and left["status"]!="hold" and not self.old(left,"例外")
                    and not self.old(right,"例外") and not self.old(right,"时间")):
                self.accept(right,"条件",trigger,"followup",self.at(a["end"],b["start"]),source=left)
        # A prerequisite before 方可 constrains its predicate. Keep the outer condition on a parallel notice.
        if (b["text"] in ("公告","通知","通报","告知") and re.fullmatch(r"[，,]并向[^。；;，,\n]{1,16}",gap)
                and left["fact"]["actors"] and left["fact"]["actors"]==right["fact"]["actors"]):
            common={span(d) for d in self.old(right,"条件")}&{span(d) for d in self.old(left,"条件")}
            for d in self.old(right,"条件"):
                if (span(d) in common and len(common)>1 and d["end"]+2==a["start"] and
                        self.text(d["end"],a["start"])=="方可" and re.fullmatch(r"经(?:批准|许可|审核)后",d["text"])):
                    self.reject(right,d,"approval",self.at(d["start"],a["end"]))

    def penalty_chain(self):
        facts=[f for f in self.facts if f["fact"]["kind"]=="后果"]
        if (len(facts)<2 or len(facts)!=len(self.facts) or any(aid(f) in self.unreviewed or
                aid(f) not in self.eligible or f.get("violation") for f in facts)):
            return
        first=facts[0]
        agency=self.actor(first)
        pieces=self.old(first,"条件")
        trigger=pat.common_trigger(self.seg,head(first),pieces,agency)
        if not trigger:
            return
        common,party=trigger
        chain=pat.sanctions(self.seg,[head(f) for f in facts],common,party)
        if not chain:
            return
        branches,exception=chain
        allowed={span(d) for d in pieces+[common]+[br.cue for br in branches if br.cue]}
        by_pos={span(head(f)):f for f in facts}
        # Preflight the whole construction before changing any role. Reject a separate actor,
        # an unrelated trigger or an independently named offender.
        for br in branches:
            for h in br.heads:
                f=by_pos[span(h)]
                if (any(span(d)!=span(agency) for d in self.matches(f,"执行") if d["status"]!=roles.EXCLUDE) or
                        any(span(d) not in allowed for d in self.old(f,"条件")) or
                        any(d["text"]!=party["text"] and not (br.destination and
                            d["text"] in (br.destination["text"],"向"+br.destination["text"]))
                            for d in self.old(f,"被处理")) or
                        any(not exception or not roles.contains(exception[1],d)
                            for d in self.matches(f,"例外") if d["status"]!=roles.EXCLUDE)):
                    return
        for br in branches:
            for h in br.heads:
                f=by_pos[span(h)]
                source=first if f is not first else None
                for d in self.active(f,"条件"):
                    if span(d)!=span(common) and (not br.cue or span(d)!=span(br.cue)):
                        self.reject(f,d,"common" if roles.contains(common,d) else "branch_limit",br.proof)
                self.accept(f,"条件",common,"common",br.proof,*pieces,source=source)
                self.accept(f,"执行",agency,"agency",common,br.proof,source=source)
                if br.cue:
                    self.accept(f,"条件",br.cue,"branch",br.proof)
                for d in self.matches(f,"被处理"):
                    if br.destination or span(d)!=span(party):
                        self.reject(f,d,"destination" if br.destination else "party",br.proof)
                if br.destination:
                    self.accept(f,"接收",br.destination,"destination",br.proof,endpoint="transfer")
                else:
                    self.accept(f,"被处理",party,"party",common,br.proof,source=source)
                if exception:
                    for d in self.matches(f,"例外"):
                        if span(d)!=span(exception[0]) and roles.contains(exception[1],d):
                            self.reject(f,d,"priority",exception[1])
                    self.accept(f,"例外",exception[0],"priority",exception[1],br.proof)
                    if f["remaining"]==["exception_scope"] and f.get("prior_role_state",{}).get("status") in ("direct","multi"):
                        self.releases[aid(f)]="exception_scope"
                context=dict(common=common,agency=agency,party=party,branch=br.proof)
                if br.cue:
                    context["local"]=br.cue
                if br.destination:
                    context["destination"]=br.destination
                if exception:
                    context.update(exception=exception[0],exception_clause=exception[1])
                proof={key:self.proof(value) for key,value in context.items()}
                record=dict(action_id=aid(f),sample_id=f["sample_id"],kind=br.kind,evidence=proof)
                self.penalties[aid(f)]=record
                self.changed.add(aid(f))

    def finish(self,f):
        key=aid(f)
        local=self.rows[key]
        before=self.before[key]
        gate=self.releases.get(key)
        if (gate and f["remaining"]==[gate] and not f["action"]["warnings"] and not f.get("context_warnings")
                and not any(d["status"]==roles.HOLD for d in local) and
                len(self.active(f,"执行"))==1 and (gate!="exception_scope" or len(self.active(f,"例外"))==1)):
            f["remaining"]=[]
            f["status"]="direct"
        # v4 uses one field for the two endpoint types. Keep the receiving authority explicitly
        # typed in the final record and omit it from the older graph's sanction target projection.
        transfers=[d for d in local if d.get("endpoint")=="transfer" and d["status"]==roles.APPLY]
        if key in self.penalties:
            # Keep the common trigger before the local branch in each representation.
            local.sort(key=lambda d:(d["role"]=="条件",d["start"] if d["role"]=="条件" else 0))
        for d in transfers:
            d["role"]="被处理"
        old_formula=self.data["condition_formulas"].pop(key,None)
        super().finalize(f)
        if f["status"]=="direct" and any(s["mode"]=="role_scope" for s in f["field_support"].values()):
            f["status"]="multi"
        if key in self.penalties:
            ids=set(self.penalties[key]["evidence"].values())
            f["evidence_ids"]=sorted(set(f["evidence_ids"])|ids)
            f["scope_evidence"]=sorted(set(f["scope_evidence"])|ids)
            self.data["condition_formulas"][key]["logic"]="all"
        elif old_formula and before["fields"]["conditions"]==f["fact"]["conditions"]:
            self.data["condition_formulas"][key]=old_formula
        for d in transfers:
            d["role"]="接收"
            new_id=graph.uid("role",key,"接收",span(d))
            f["role_ids"]=[new_id if rid==d["role_id"] else rid for rid in f["role_ids"]]
            d["role_id"]=new_id
        if f["fact"]["kind"]=="后果":
            event=events.event_record(f,local,self.idx,self.seg)
            if transfers:
                event["receiving_authority"]=[self.at(*span(d)) for d in transfers]
                event["evidence_ids"]=sorted(set(event["evidence_ids"])|{self.proof(d) for d in transfers})
            self.data["consequences"]=[event if e["action_id"]==key else e for e in self.data["consequences"]]
        self.data["subject_audit"].append(dict(sample_id=f["sample_id"],fact_id=f["fact_id"],action_id=key,
            before=before,status=f["status"],remaining=f["remaining"].copy(),
            released=gate if gate and gate not in f["remaining"] else None,changes=self.log[key]))

    def propose(self):
        self.penalty_chain()
        valid=[f for f in self.facts if aid(f) in self.eligible and f["fact"]["kind"]=="要求"
               and aid(f) not in self.unreviewed]
        for f in valid:
            self.local(f)
            self.modifier(f)
            self.periodic(f)
        self.parentheticals()
        self.beneficiaries(valid)
        for left,right in zip(self.facts,self.facts[1:]):
            if left not in valid or aid(right) not in self.eligible or right["fact"]["kind"]!="要求":
                continue
            if head(left)["end"]>=head(right)["start"]:
                continue
            self.referenced_subject(left,right)
            if right in valid:
                self.supporting_subject(left,right)
                self.condition_boundary(left,right)

    def run(self):
        # Proposals edit only the local role lists. Delay fact and graph projections until
        # every inherited decision in this target has passed the review check.
        try:
            self.propose()
        except ScopeConflict as exc:
            fid,role,reason=exc.args
            for key,values in self.orig.items():
                self.rows[key][:]=values
            self.data["scope_conflicts"].append(dict(fact_id=fid,role=role,reason=reason))
            return
        self.data["penalty_scope"].extend(self.penalties.values())
        for f in self.facts:
            if aid(f) in self.changed:
                self.finish(f)

def normalize(plan,original):
    """Read previous evidence by identity. Do not change its action inventory or prior artifacts."""
    ev.check(original["version"]==previous.VERSION,"Expected v11 local evidence")
    plan=list(plan)
    data=deepcopy(original)
    data.update(version=VERSION,subject_audit=[],penalty_scope=[],scope_conflicts=[])
    idx=ev.Index(events.actions.source_rows(plan))
    by_fact,jobs=defaultdict(list),defaultdict(list)
    for d in data["role_decisions"]:
        by_fact[d["fact_id"]].append(d)
    for f in data["facts"]:
        jobs[f["job_id"]].append(f)
    ev.check(len(jobs)==len(plan) and set(jobs)=={j["job_id"] for j,_ in plan},"Plan mismatch")
    for job,sid in plan:
        targets=events.p.targets(job)
        for f in jobs[job["job_id"]]:
            ev.check(f["sample_id"]==sid and f["review_status"]=="pending","Wrong sample")
            if f["status"]=="quarantine":
                continue
            seg=targets[f["target"]]
            ev.check((f["unit_id"],f["doc_version_id"])==(seg["unit_id"],seg["doc_version_id"]),"Wrong version")
        for key,seg in targets.items():
            idx.bind(seg)
            facts=[f for f in jobs[job["job_id"]] if f["target"]==key and f.get("action") and f["status"]!="quarantine"]
            for f in facts:
                primary=f["fact"]["source_span"]
                ev.check(primary["body_sha256"]==seg["body_sha256"] and primary["unit_id"]==seg["unit_id"] and
                         events.roles.checked_span(idx,seg,dict(primary,text=f["fact"]["quote"])) in f["support_roles"]["primary"]
                         and events.roles.checked_span(idx,seg,head(f)) in f["support_roles"]["action"],"Wrong anchor")
                for d in by_fact[f["fact_id"]]:
                    ev.check(d["action_id"]==aid(f) and d["target"]==key and d["sample_id"]==sid and
                             events.roles.checked_span(idx,seg,d)==d["evidence_id"],"Wrong role")
            if sid not in data["link_audit"]:
                Scope(seg,facts,by_fact,data,idx).run()
    changed={a["fact_id"] for a in data["subject_audit"]}
    # Preserve the original order for unchanged roles, including any rolled-back target.
    data["role_decisions"]=[deepcopy(d) for d in original["role_decisions"] if d["fact_id"] not in changed]+[
        d for f in data["facts"] if f["fact_id"] in changed for d in by_fact[f["fact_id"]]]
    ev.check(all(data["spans"].get(k,v)==v for k,v in idx.spans.items()),"Evidence collision")
    data["spans"].update(idx.spans)
    return data


def build(plan,base,action_records,role_records,ledger):
    plan=list(plan)
    return normalize(plan,previous.build(plan,base,action_records,role_records,ledger))


def preview(plan,bundle):
    ev.check(bundle["version"]==VERSION,"Expected v12 subject evidence")
    transfers={d["action_id"]:d for d in bundle["role_decisions"] if
               d.get("endpoint")=="transfer" and d["status"]==roles.APPLY}
    rows=[]
    for f in bundle["facts"]:
        if f.get("action") and aid(f) in transfers:
            ev.check(f["fact"]["recipients"]==[transfers[aid(f)]["text"]],"Conflicting transfer endpoint")
            f=dict(f,fact=dict(f["fact"],recipients=[]))
        rows.append(f)
    result=previous.ma.preview(plan,dict(bundle,facts=rows))
    nodes=result["action_nodes"]
    result["penalty_scope"]=[d for d in bundle["penalty_scope"] if d["action_id"] in nodes]
    for k,d in transfers.items():
        if k in nodes:
            result["withheld_roles"].append(dict(fact_id=d["fact_id"],field=d["field"],reason="receiving_authority"))
    return result
