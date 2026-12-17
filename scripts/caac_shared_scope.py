"""Cross-sentence scope on reviewed events. Reads a single target at a time, without annotations."""
from collections import defaultdict
from copy import deepcopy
import re

import caac_condition_groups as lists
import caac_event_links as prev
import caac_role_scope as roles
import caac_role_time as clock

sc,ev,graph=prev.sc,prev.ev,prev.graph
VERSION="scope-v8"
MODAL=r"(?:应当|必须|不得|可以|应|须|严禁|禁止)"
PARTY=r"(?:委任代表|代表|部门|机构|人员|单位|机关|公司|企业|承运人|申请人|经营人|委员会|机场|局|员|方|人)"
ACTOR=re.compile(PARTY+r"$")
OBJECT=re.compile(r"(?:航空器|飞行器|无人机|车辆|设备|设施|船舶)$")
SWITCH=re.compile(r"但(?:是)?|若|如(?:果)?|除非|除外|另由|改由|并由|交由|转由|另行|方可|则由|委托|责令|要求|[；;：:！？\n]")
REASONS={
    "numbered_trigger":"逐项绑定完整条件","inline_choice":"分离并列情形、连接词与共同当事人",
    "condition_material":"将违规情形中的材料留在情形内","list_subject":"按正文总领句定位执行者",
    "nested_subject":"条件内部参与者不承担主动作","embedded_content":"目的或内容不作触发条件",
    "constrained_object":"以受约束对象的完整范围为条件","technical_object":"受约束物不作责任人",
    "local_trigger":"补全同句条件中的主体","conditional_duty":"同句条件分支沿用明确主体",
    "next_subject":"后句省略主体且有明确承接词","next_scope":"紧邻禁令沿用适用范围",
    "requester":"按请求情形确定交付对象","notification":"通知接收方承担紧邻后续动作",
    "escalation":"同一处置链上的加重情形保留共同前提","enforcement":"同句连续处置沿用机关",
    "need":"按需办理的前置条件","precondition":"区分动作启动条件与最迟期限",
    "deadline":"去除截止期限前的情态词"}


def span(d):
    return d["start"],d["end"]


def head(f):
    return f["action"]["focus"]


def aid(f):
    return f["action"]["action_id"]


def applied(rows,role):
    return [d for d in rows if d["status"]==roles.APPLY and d["role"]==role]


def explicit(row):
    return row["status"]==roles.APPLY and row.get("origin") not in ("shared","scope_rule") and not row.get("from_action")


def local_subject(gap,following):
    """Limit carry-over to adjacent clauses with an overt backward reference."""
    if not re.fullmatch(r"[^。！？；;：:\n.]*[。.] *"+MODAL+r"(?:当场|及时|立即|直接|继续)?",gap):
        return False
    return (not SWITCH.search(gap) and not re.search(r"(?:[，,]|由|并)[^。.\n，,]{0,18}"+PARTY,gap) and
            bool(re.match(r"(?:其中|该项|上述|前述|前款所述|该(?:信息|材料|结果|文件|方案|记录|报告))",following)))


class Target:
    def __init__(self,seg,facts,by_fact,data,idx):
        self.seg,self.t,self.off=seg,seg["text"],seg["start"]
        self.facts=sorted(facts,key=lambda f:span(head(f)))
        self.rows={aid(f):by_fact[f["fact_id"]] for f in self.facts}
        self.orig=deepcopy(self.rows)
        # Do not replace fields never reviewed by the role pass. The only
        # exception below accounts for both fields with unique literal evidence.
        self.unreviewed={aid(f) for f in self.facts if not self.orig[aid(f)] and
                         any(f["fact"].get(k) for k in prev.p.LISTS[:-1])}
        self.data,self.idx=data,idx
        self.groups=data["groups"]
        self.log=defaultdict(list)
        self.changed=set()
        self.complete=set()

    def at(self,x,y):
        return sc.evidence(self.seg,x-self.off,y-self.off)

    def text(self,x,y):
        if not self.off<=x<=y<=self.seg["end"]:
            raise ValueError("Scope outside target")
        return self.t[x-self.off:y-self.off]

    def active(self,f,role):
        return applied(self.rows[aid(f)],role)

    def proof(self,item):
        return prev.roles.checked_span(self.idx,self.seg,item)

    def note(self,f,d,rule,op,source=None,support=()):
        self.changed.add(aid(f))
        ids=[self.proof(head(f)),self.proof(d)]+[self.proof(v) for v in support]
        if source is not None:
            ids.append(self.proof(head(source)))
        self.log[aid(f)].append(dict(action_id=aid(f),sample_id=f["sample_id"],role=d["role"],op=op,
            rule=rule,term=self.at(*span(d)),from_action=aid(source) if source else None,
            evidence_ids=sorted(set(ids))))

    def drop(self,f,d,rule):
        if d["status"]!=roles.APPLY:
            return
        self.note(f,d,rule,"exclude")
        d["prior_decision"]=dict(status=d["status"],reason=d["reason"])
        roles.decide(d,roles.EXCLUDE,rule)

    def add(self,f,role,term,rule,source=None,support=()):
        if aid(f) in self.unreviewed and rule!="constrained_object":
            return
        if source is not None and (source["unit_id"]!=f["unit_id"] or source["target"]!=f["target"]
                                   or head(source)["end"]>head(f)["start"]):
            raise ValueError("Invalid sharing direction")
        self.proof(term)
        local=self.rows[aid(f)]
        found=[d for d in local if d["role"]==role and span(d)==span(term)]
        if found:
            if any(d["status"]==roles.APPLY for d in found):
                return
            d=found[0]
            if d["status"]!=roles.HOLD or d["reason"] not in ("cross_sentence","cross_branch","unclear_time"):
                return
            d["prior_decision"]=dict(status=d["status"],reason=d["reason"])
            roles.decide(d,roles.APPLY,rule)
        else:
            d=dict(self.at(*span(term)),action_id=aid(f),role=role,target=f["target"],host_type="action",
                   candidate=None,origin="scope_rule",slot=local[0]["slot"] if local else None,
                   status=roles.APPLY,reason=rule)
            local.append(d)
        if source is not None:
            d["from_action"]=aid(source)
        if role=="时间":
            d["timing"]=clock.structured(d["text"],role,head(f)["text"])
        self.note(f,d,rule,"apply",source,support)

    def install(self,targets,logic,terms,cues,rule):
        ids=[aid(f) for f in targets]
        group=lists.assemble(ids,logic,terms,cues,rule)
        gid=group["group_id"]
        group["member_evidence"]=[self.proof(t) for t in terms]
        group["operator_evidence"]=[self.proof(c) for c in cues]
        self.groups[gid]=group
        for f in targets:
            if gid not in f["action"]["group_ids"]:
                f["action"]["group_ids"].append(gid)
            self.changed.add(aid(f))
            for term in terms:
                self.add(f,"条件",term,rule,support=cues[:1])
            actual={span(d) for d in self.active(f,"条件")}
            if all(span(t) in actual for t in terms):
                self.complete.add(aid(f))
            else:
                prev.hold(f,"partial_condition_group")
        return gid

    def numbered_conditions(self):
        old={g["group_id"]:g for f in self.facts for k in f["action"]["group_ids"]
             if (g:=self.groups[k])["axis"]=="conditions"}
        checked=set()
        for h in lists.headings(self.seg):
            governed=[f for f in self.facts if h["start"]<=head(f)["start"]<h["stop"]]
            if not governed:
                continue
            ids={aid(f) for f in governed}
            candidates=[g for g in old.values() if ids.intersection(g["members"])]
            valid=(h["logic"]!="unresolved" and not ids.intersection(self.unreviewed) and len(candidates)<=1 and
                   all(set(g["members"])==ids and g["logic"] in ("unresolved",h["logic"]) for g in candidates))
            # Require an affirmative action in the heading, not one found in a qualifier.
            if any(roles.overlaps(h["cue"],head(f)) or not re.search(
                   MODAL+(r"|予以|给予" if f["fact"]["kind"]=="后果" else ""),
                   self.text(h["start"],head(f)["start"])) for f in governed):
                valid=False
            if len(governed)>1:
                valid=valid and any(g["axis"]=="actions" and set(g["members"])==ids and g["logic"]=="all"
                                    for g in self.groups.values())
            # A predicate in the middle of a listed trigger is never another duty.
            terms=[item["term"] for item in h["items"]]
            # A prior list can include its item numbers. Do not silently repair a
            # disagreement in the item count, order, or underlying evidence.
            for prior in candidates:
                old_terms=prior["alternatives"]
                if len(old_terms)!=len(terms) or any(
                        not roles.contains(before,after) or
                        before["start"]<item["number"]["start"] or before["end"]!=after["end"] or
                        self.text(*span(before))!=before["text"]
                        for before,after,item in zip(old_terms,terms,h["items"])):
                    valid=False
            if terms and any(h["stop"]<head(f)["start"]<terms[-1]["end"] for f in self.facts):
                valid=False
            if terms and any(d["status"]==roles.HOLD and d["role"]=="条件" and
                             any(roles.overlaps(t,d) for t in terms)
                             for f in governed for d in self.rows[aid(f)]):
                valid=False
            if not valid:
                for f in governed:
                    prev.hold(f,"uncertain_condition_group")
                continue
            for g in candidates:
                self.groups.pop(g["group_id"])
                checked.add(g["group_id"])
                for f in governed:
                    f["action"]["group_ids"].remove(g["group_id"])
            for f in governed:
                for d in self.active(f,"条件"):
                    if (roles.contains(h["cue"],d) or any(roles.contains(x,d) and span(x)!=span(d) for x in terms)):
                        self.drop(f,d,"numbered_trigger")
            gid=self.install(governed,h["logic"],terms,[h["cue"]],"numbered_trigger")
            self.groups[gid]["number_evidence"]=[self.proof(x["number"]) for x in h["items"]]
            self.groups[gid]["previous_groups"]=[g["group_id"] for g in candidates]
        for k in old.keys()-checked:
            for f in self.facts:
                if aid(f) in old[k]["members"]:
                    prev.hold(f,"uncertain_condition_group")

    def inline_conditions(self,f):
        if any(self.groups[k]["axis"]=="conditions" for k in f["action"]["group_ids"]):
            return
        original=self.orig[aid(f)]
        choice=lists.inline(self.seg,applied(original,"条件"),applied(original,"被处理"))
        if not choice:
            return
        old,terms,connectors=choice
        if terms[-1]["end"]>head(f)["start"]:
            return
        if not re.fullmatch(r"[，,](?:予以|给予|应当|可以|必须|不得)?",self.text(terms[-1]["end"],head(f)["start"])):
            # An inherited group must already be grounded on a previous sanction in
            # the same sentence. No propagation from a newly added link.
            prevs=[p for p in self.facts if terms[-1]["end"]<=head(p)["start"]<head(f)["start"]]
            if not prevs or f["fact"]["kind"]!="后果":
                return
            p=prevs[-1]
            gap=self.text(head(p)["end"],head(f)["start"])
            if (p["fact"]["kind"]!="后果" or not re.fullmatch(r"[^。；;\n]*[；;]\s*情节(?:特别)?严重的[，,]",gap)
                    or {span(x) for x in applied(original,"被处理")}!=
                       {span(x) for x in applied(self.orig[aid(p)],"被处理")}
                    or not {span(c) for c in old} <= {span(c) for c in applied(self.orig[aid(p)],"条件")}):
                return
        for d in self.active(f,"条件"):
            if any(span(d)==span(v) for v in old) and not any(span(d)==span(v) for v in terms):
                self.drop(f,d,"inline_choice")
        for d in self.active(f,"材料"):
            if not d.get("group_id") and any(roles.contains(x,d) and
                    re.match(r"(?:不|未|拒不)(?:提供|提交|出示)",x["text"]) for x in terms):
                self.drop(f,d,"condition_material")
        self.install([f],"any",terms,connectors,"inline_choice")


    def heading_subjects(self):
        pattern=re.compile(r"(?:^|\n|第[\d.一二三四五六七八九十百零]+条)\s*"
                           r"(?P<actor>[\u4e00-\u9fff]{1,26}?"+PARTY+r")"+MODAL+
                           r"(?:(?:[^。；;：:\n]{0,75})?(?:遵守|履行|执行|承担|落实)(?:下列|以下)"
                           r"(?:要求|规定|义务|职责|事项|责任|程序|原则))?[：:](?=\s*[（(])")
        for m in pattern.finditer(self.t):
            items=lists.numbered(self.seg,m.end()-1)
            if (not items or re.search(r"应当|必须|以及|或者|对于|负责|委托|另由|改由",m["actor"])
                    or re.search(r"由|委托|责令|另行|但是|指定",self.t[m.end("actor"):m.end()])):
                continue
            actor=sc.evidence(self.seg,*m.span("actor"))
            proof=sc.evidence(self.seg,m.start("actor"),m.end())
            for item in items:
                term=item["term"]
                if re.search(r"(?:[，,]|^)\s*(?:另由|由|改由|但|对[^，,]+责令)|"+PARTY+MODAL,term["text"]):
                    continue
                for f in self.facts:
                    if f["fact"]["kind"]!="要求" or not roles.contains(term,head(f)):
                        continue
                    local=self.rows[aid(f)]
                    if any(d["role"]=="执行" and d["status"]==roles.HOLD and
                           d["reason"]!="cross_sentence" for d in local):
                        continue
                    actors=self.active(f,"执行")
                    inner=[d for d in actors if any(roles.contains(c,d) and
                           c["text"].startswith(("在","当")) and c["text"].endswith(("时","后"))
                           for c in self.active(f,"条件"))]
                    if any(v not in inner and (v["text"]!=actor["text"] or v.get("group_id")) for v in actors):
                        continue
                    before=self.text(term["start"],head(f)["start"])
                    if (re.search(r"委托|责令|另行|改由|转由",before) or
                            re.search(r"(?:^|[，,])[^，,]{0,16}"+PARTY+r"$",before)):
                        continue
                    for d in actors:
                        if d in inner or span(d)!=span(actor):
                            self.drop(f,d,"nested_subject" if d in inner else "list_subject")
                    self.add(f,"执行",actor,"list_subject",support=[proof,item["number"]])
                    for cond in self.active(f,"条件"):
                        if (head(f)["text"] in ("确保","保证") and cond["start"]==head(f)["end"] and
                                cond["end"]==term["end"] and not cond["text"].endswith(("的","时","后"))):
                            self.drop(f,cond,"embedded_content")
                            self.add(f,"内容",cond,"embedded_content",support=[proof])

    def object_scope(self,f):
        """Read a whole attributive restriction, including its object, as one condition."""
        h=head(f)
        if f["fact"]["kind"]!="要求":
            return
        actors=self.active(f,"执行")
        conds=self.active(f,"条件")
        if not actors and not self.rows[aid(f)] and "new_action_role_review" in f["remaining"]:
            # Unverified roles on newly located predicates are never assumed. Require
            # all original fields to be accounted for by the two literal occurrences.
            raw=f["fact"]
            if any(raw[k] for k in prev.p.LISTS[:-1] if k not in ("actors","conditions")):
                return
            def single(k):
                support=f["field_support"].get(k+"[0]",{})
                loc=support.get("locations",[])
                if len(raw[k])==1 and len(loc)==1 and support["mode"]=="literal":
                    x=self.at(*loc[0])
                    return [x] if x["text"]==raw[k][0] else []
                return []
            actors,conds=single("actors"),single("conditions")
        if len(actors)!=1 or len(conds)!=1 or actors[0].get("group_id"):
            return
        agent,c=actors[0],conds[0]
        if not OBJECT.search(agent["text"]) or h["text"] not in ("飞行","行驶","运行","接受","停放","通行","航行"):
            return
        if c["end"]==agent["start"] and re.fullmatch(r"在[^，。；;\n]{1,28}的",c["text"]):
            if agent["end"]>h["start"]:
                return
            tail=self.text(agent["end"],h["start"])
            if not re.match(MODAL,tail) or SWITCH.search(tail) or re.search(r"[，,](?!并)|[，,]并由",tail):
                return
            whole=self.at(c["start"],agent["end"])
            for d in self.active(f,"执行")+self.active(f,"条件"):
                self.drop(f,d,"constrained_object")
            self.add(f,"条件",whole,"constrained_object")
            self.add(f,"对象",agent,"constrained_object",support=[whole])
        elif (agent["end"]==c["start"] and re.fullmatch(r"在[^，。；;\n]{1,28}(?:境内|区域内|范围内|空域内)",c["text"])
              and c["end"]<=h["start"] and re.match(MODAL,self.text(c["end"],h["start"]))):
            for d in self.active(f,"执行"):
                self.drop(f,d,"technical_object")
            self.add(f,"对象",agent,"technical_object",support=[c])

    def local_conditions(self,f):
        h=head(f)
        if f["fact"]["kind"]!="要求":
            return
        actors=self.active(f,"执行")
        for c in self.active(f,"条件"):
            if (len(actors)==1 and actors[0]["end"]==c["start"] and c["end"]<h["start"]
                    and re.fullmatch(r"(?:发现|收到|获知|查明|确认)[^，,。；;\n]+的",c["text"])
                    and re.match(r"[，,]"+MODAL,self.text(c["end"],h["start"]))):
                self.drop(f,c,"local_trigger")
                self.add(f,"条件",self.at(actors[0]["start"],c["end"]),"local_trigger")
            # The requester in an explicit request is the addressee of this delivery,
            # even if the previous sentence described a different exchange.
            req=re.fullmatch(r"(旅客|用户|[^，,。；;\n]{1,18}?(?:旅客|申请人|用户|当事人|单位|人))要求(?:出具|提供|开具)(.+)的",c["text"])
            if (req and h["text"] in ("提供","出具","开具") and c["end"]<h["start"] and
                    not any(v["role"]=="接收" for v in self.rows[aid(f)]) and len(actors)>=1 and
                    any(d["text"]==req[2] and roles.contains(c,d) for d in self.active(f,"材料")) and
                    not re.search(r"向|交给|另行|代为|转交|[。；;\n]",self.text(c["end"],h["start"]))):
                self.add(f,"接收",self.at(c["start"],c["start"]+len(req[1])),"requester",support=[c])
        for d in self.active(f,"依据"):
            if (re.fullmatch(r"根据[^。；;，,\n]{2,24}的需要",d["text"]) and d["end"]<=h["start"] and
                    re.match(r"[，,]",self.text(d["end"],h["start"])) and not self.active(f,"条件")):
                self.drop(f,d,"need")
                self.add(f,"条件",self.at(d["start"]+2,d["end"]),"need",support=[d])
        # A start condition before the action and a separate latest deadline after it.
        deadlines=[d for d in self.active(f,"时间") if re.fullmatch(
            r"最迟(?:应当|必须)在[^。；;，,\n]{2,45}(?:前|以前|之内|内)",d["text"]) and h["end"]<=d["start"]]
        if len(deadlines)==1:
            deadline=deadlines[0]
            if not re.fullmatch(r"[^，。；;\n]{0,16}[（(]",self.text(h["end"],deadline["start"])):
                return
            for d in list(self.rows[aid(f)]):
                if (d["status"]==roles.HOLD and d["reason"]=="unclear_time" and d["role"]=="时间"
                        and d["end"]==h["start"] and d["text"].endswith("后") and d["start"]>self.off and
                        self.text(d["start"]-1,d["start"])=="在"):
                    self.add(f,"条件",self.at(d["start"]-1,d["end"]),"precondition",support=[deadline])
                    roles.decide(d,roles.EXCLUDE,"precondition")
            self.drop(f,deadline,"deadline")
            self.add(f,"时间",self.at(deadline["start"]+deadline["text"].index("在"),deadline["end"]),
                     "deadline",support=[deadline])


    def adjacent(self,left,right):
        """One hop only. A trigger, actor or right-hand participant must be locally evidenced."""
        x,y=head(left),head(right)
        if x["end"]>y["start"] or left["fact"]["kind"]!=right["fact"]["kind"]:
            return
        if left["status"] not in ("direct","multi") or left["action"]["warnings"]:
            return
        gap=self.text(x["end"],y["start"])
        if len(gap)>140:
            return
        previous=self.orig[aid(left)]
        actors=[v for v in applied(previous,"执行") if explicit(v) and ACTOR.search(v["text"])]
        conditions=[v for v in applied(previous,"条件") if explicit(v)]
        # Never turn an optional set of conditions into unconditional individual prerequisites.
        if any(self.groups[g]["axis"]=="conditions" for g in left["action"]["group_ids"]):
            return
        present=self.active(right,"执行")
        current=self.active(right,"条件")
        may_actor=(len(actors)==1 and not present and not any(d["role"]=="执行"
                   for d in self.rows[aid(right)]) and not actors[0].get("group_id"))
        if left["fact"]["kind"]=="后果":
            if any(d["role"]=="例外" for d in previous):
                return
            if (len(conditions)==1 and conditions[0]["text"].startswith("违反") and
                    conditions[0]["text"].endswith("的") and len(actors)==1 and
                    {span(v) for v in actors}=={span(v) for v in present} and
                    re.fullmatch(r"[^。；;\n]*[；;]\s*情节(?:特别)?严重的[，,]",gap) and
                    any(re.fullmatch(r"情节(?:特别)?严重的",v["text"]) for v in current)):
                self.add(right,"条件",conditions[0],"escalation",left,support=actors)
            if (may_actor and x["text"] in ("责令","警告") and y["text"] in ("处","处以","并处","没收") and
                    re.fullmatch(r"[^。；;\n，,]{0,24}[，,][^，,。；;\n]{2,45}的[，,]对[^，,。；;\n]{2,28}",gap)
                    and not re.search(r"由|但|或者|另|移送|移交|委托|分别|改为",gap) and
                    len(current)==1 and current[0]["start"]>=x["end"] and
                    len(self.active(right,"被处理"))==1 and self.active(right,"被处理")[0]["end"]==y["start"]):
                self.add(right,"执行",actors[0],"enforcement",left,support=current)
            return
        tail=self.text(y["end"],min(y["end"]+15,self.seg["end"]))
        if (may_actor and not current and not conditions and not applied(previous,"例外")
                and local_subject(gap,tail)):
            self.add(right,"执行",actors[0],"next_subject",left)
        elif (may_actor and len(current)==1 and re.fullmatch(r"[，,]属于[^，,。；;\n]+的[，,](?:不得|必须|应当)",gap)
              and current[0]["start"]==x["end"]+1 and current[0]["text"].startswith("属于")):
            self.add(right,"执行",actors[0],"conditional_duty",left,support=current)
        if current or any(d["role"]=="条件" for d in self.rows[aid(right)]) or len(conditions)!=1:
            return
        if any(d["role"]=="例外" for d in previous):
            return
        c=conditions[0]
        # A geographical restriction can continue into a short adjacent prohibition
        # only when both predicates have the same overt object.
        if (not present and re.fullmatch(r"在[^，,。；;\n]{1,24}(?:境内|区域内|范围内|空域内)",c["text"])
                and re.fullmatch(r"[。.] *(?:禁止|不得|严禁)",gap)):
            lead=self.text(c["end"],x["start"]) if c["end"]<=x["start"] else ""
            obj=re.match(r"([^，。；;！？\n]{2,12})(?:[，。；;！？\n]|$)",tail)
            if obj and lead.endswith(obj[1]):
                self.add(right,"条件",c,"next_scope",left,support=[self.at(y["end"],y["end"]+len(obj[1]))])
        # Notification hand-off. The next sentence names the notified party itself.
        if len(present)==1 and re.fullmatch(r"[^。；;\n]*。[^。；;\n]+",gap) and c["text"].endswith(("的","时")):
            prefix=gap.split("。")[1]
            if (not re.fullmatch(re.escape(present[0]["text"])+MODAL+r"(?:按照[^，。；;]{1,18}|及时|立即)?",prefix)
                    or y["text"] not in ("发布","公告","通告","通报") or not explicit(present[0])):
                return
            for src in self.facts:
                if head(src)["start"]>x["start"] or head(src)["text"] not in ("通知","告知","通报"):
                    continue
                before=self.orig[aid(src)]
                if not any(span(k)==span(c) for k in applied(before,"条件")):
                    continue
                if aid(src)!=aid(left) and not any(g in left["action"]["group_ids"] and
                        self.groups[g]["axis"]=="actions" and self.groups[g]["logic"]=="all"
                        for g in src["action"]["group_ids"]):
                    continue
                for recipient in applied(before,"接收"):
                    if (src["status"] in ("direct","multi") and head(src)["end"]<=x["end"] and
                            explicit(recipient) and recipient["text"].removeprefix("有关")==present[0]["text"] and
                            not re.search(r"[。；;\n]|但是|另由",self.text(head(src)["end"],x["end"]))):
                        self.add(right,"条件",c,"notification",src,support=[recipient,present[0]])

    def finalize(self,f):
        local=self.rows[aid(f)]
        keys=f["action"]["group_ids"]
        groups=[self.groups[k] for k in keys if self.groups[k]["axis"]=="conditions"]
        linked={span(d) for d in self.active(f,"条件")}
        if (aid(f) in self.complete and groups and f["remaining"]==["partial_condition_group"]
                and f.get("prior_role_state",{}).get("status") in ("direct","multi")
                and not f["action"]["warnings"] and not f.get("context_warnings") and
                not any(d["status"]==roles.HOLD for d in local) and
                all(g["logic"] in ("any","all") and len(g["alternatives"])>=2 and
                    all(span(m) in linked for m in g["alternatives"]) for g in groups)):
            f["resolved_scope_warnings"]=list(f["remaining"])
            f["remaining"]=[]
            f["status"]=f["prior_role_state"]["status"]
        if aid(f) in self.changed:
            role_groups=[g for g in self.data["role_groups"] if g["action_id"]==aid(f)]
            prev.rebind(f,local,self.idx,self.seg,role_groups)
            ids={v for change in self.log[aid(f)] for v in change["evidence_ids"]}
            for g in groups:
                ids.update(g.get("operator_evidence",[]))
                ids.update(g.get("number_evidence",[]))
            f["evidence_ids"]=sorted(set(f["evidence_ids"])|ids)
            f["scope_evidence"]=sorted(set(f["scope_evidence"])|ids)
        group_terms={span(v) for g in groups for v in g["alternatives"]}
        parts=[dict(role_id=d["role_id"],evidence_id=d["evidence_id"]) for d in self.active(f,"条件")
               if span(d) not in group_terms]
        for g in groups:
            parts.append(dict(group_id=g["group_id"],logic=g["logic"],
                              members=g.get("member_evidence",[])))
        if parts:
            # Do not silently assume that unrelated flat fields are conjunctive.
            common=groups and all(g.get("origin")=="inline_choice" for g in groups) and all(
                d["text"].startswith("违反") or re.fullmatch(r"情节(?:特别)?严重的",d["text"])
                for d in self.active(f,"条件") if span(d) not in group_terms)
            confirmed=(len(parts)==1 or common or bool(f.get("violation")) or
                       any(c["rule"] in ("escalation","precondition") for c in self.log[aid(f)]))
            self.data["condition_formulas"][aid(f)]=dict(logic="all" if confirmed else "unspecified",parts=parts)
        self.data["scope_changes"].extend(self.log[aid(f)])

    def run(self):
        self.numbered_conditions()
        self.heading_subjects()
        for f in self.facts:
            self.inline_conditions(f)
            self.object_scope(f)
            self.local_conditions(f)
        for left,right in zip(self.facts,self.facts[1:]):
            self.adjacent(left,right)
        for f in self.facts:
            self.finalize(f)


def normalize(plan,original):
    if original["version"]!=prev.VERSION:
        raise ValueError("Expected the version 7 event bundle")
    data=deepcopy(original)
    data.update(version=VERSION,scope_changes=[],condition_formulas={},consequences=[])
    idx=ev.Index(prev.actions.source_rows(plan))
    jobs=defaultdict(list)
    by_fact=defaultdict(list)
    for f in data["facts"]:
        jobs[f["job_id"]].append(f)
    for d in data["role_decisions"]:
        by_fact[d["fact_id"]].append(d)
    ev.check(len(plan)==len(jobs) and {j["job_id"] for j,_ in plan}==set(jobs),"Wrong plan")
    for job,sid in plan:
        src=prev.p.targets(job)
        rows=jobs[job["job_id"]]
        for f in rows:
            ev.check(f["sample_id"]==sid and f["review_status"]=="pending","Wrong task")
            if f["status"]!="quarantine":
                seg=src[f["target"]]
                ev.check((f["unit_id"],f["doc_version_id"])==(seg["unit_id"],seg["doc_version_id"]),"Foreign evidence")
        for key,seg in src.items():
            idx.bind(seg)
            facts=[f for f in rows if f["target"]==key and f.get("action") and f["status"]!="quarantine"]
            for f in facts:
                prev.roles.checked_span(idx,seg,head(f))
                for d in by_fact[f["fact_id"]]:
                    ev.check(d["action_id"]==aid(f) and d["target"]==key and
                             prev.roles.checked_span(idx,seg,d)==d["evidence_id"],"Foreign role")
            Target(seg,facts,by_fact,data,idx).run()
            for f in facts:
                if f["fact"]["kind"]=="后果":
                    data["consequences"].append(prev.event_record(f,by_fact[f["fact_id"]],idx,seg))
    data["role_decisions"]=[d for f in data["facts"] for d in by_fact[f["fact_id"]]]
    ev.check(all(data["spans"].get(k,v)==v for k,v in idx.spans.items()),"Source conflict")
    data["spans"].update(idx.spans)
    return data


def build(plan,base,records):
    return normalize(plan,prev.build(plan,base,records))


def preview(plan,bundle):
    result=prev.preview(plan,bundle)
    nodes=result["action_nodes"]
    result["condition_formulas"]={k:v for k,v in bundle["condition_formulas"].items() if k in nodes}
    # v7 already projects disjunctions. Add conjunctions with the same evidence convention.
    raw=result["graph"]
    out=graph.Graph()
    out.nodes={n["node_id"]:n for n in raw["nodes"]}
    out.edges={e["assertion_id"]:e for e in raw["edges"]}
    out.evidence={d["evidence_id"]:d for d in raw["evidence"]}
    for k,g in result["groups"].items():
        if g["axis"]!="conditions" or g["logic"]!="all":
            continue
        for i,(term,proof) in enumerate(zip(g["alternatives"],g["member_evidence"],strict=True)):
            obj=out.node("Condition",[proof,term["start"],term["end"]],dict(description=term["text"]),proof)
            for m in g["members"]:
                out.link("REQUIRES_CONDITION",nodes[m],obj,proof,logic_path=["all",k,str(i)])
    result["graph"]=out.export()
    return result
