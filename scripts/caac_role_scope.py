"""One scoped decision per action, role and occurrence. No access to reference annotations."""
from collections import defaultdict
import re

import caac_prompt_pilot as p
import caac_actions as actions
import caac_role_candidates as rc
import caac_role_time as clock

APPLY, EXCLUDE, HOLD = "applies", "excluded", "pending"
TRANSMIT = set("通知 告知 送达 发出 发送 移送 抄送 报送 转送 报告 上报 通报 申请 提交 出具 报 提出 传达 公告 颁发 颁布 分发 提供 要求 投保 寄送 寄交 转交 呈报 移交 补报 邮寄 报备 签发".split())
BREAK = re.compile(r"[。！？\n]|[，,；;](?:另由|但(?:是)?|改由|并由|而由|除非|除外)")
CLAUSE = re.compile("[。；;：:\n]")
FIELDS = {"执行":"actors", "接收":"recipients", "被处理":"recipients",
          "材料":"materials", "时间":"times","条件":"conditions", "例外":"exceptions"}


def contains(a,b):
    return a["start"] <= b["start"] and b["end"] <= a["end"]


def overlaps(a,b):
    return max(a["start"],b["start"]) < min(a["end"],b["end"])


def span(row):
    return row["start"],row["end"]


def identity(row):
    return row["slot"],row["role"],*span(row)


def decide(row,status,why):
    row.update(status=status, reason=why)


class Scope:
    def __init__(self, job, inv, facts, groups):
        self.src = p.targets(job)
        self.inv, self.slots = inv, inv["slots"]
        self.facts = {f["fact_id"]:f for f in facts}
        self.groups = groups
        self.by_loc = {(r["target"], *span(r)):cid for cid,r in inv["candidates"].items()}
        self.proposals = []
        self.by_slot = defaultdict(list)
        self.sets = []

    def text(self,key,x,y):
        seg = self.src[key]
        if not seg["start"] <= x <= y <= seg["end"]:
            raise ValueError("Out-of-target span")
        return seg["text"][x-seg["start"]:y-seg["start"]]

    def add(self, slot, role, x, y, source, state=APPLY, why="grounded"):
        head = self.slots[slot]
        key = head["target"]
        value = self.text(key,x,y)
        if not value.strip() or role not in rc.ROLES:
            raise ValueError("Invalid role mention")
        obj = dict(slot=slot, target=key, action_id=head["action_id"], role=role,
                   start=x, end=y, text=value, origin=source, status=state, reason=why,
                   host_type="action", candidate=self.by_loc.get((key,x,y)))
        self.proposals.append(obj)
        return obj

    def fact(self,i):
        return self.facts[self.slots[i]["fact_id"]]

    def gather(self, selected):
        for v in selected:
            i = v["slot"]
            if (self.slots[i]["target"] != v["target"] or self.text(v["target"],*span(v)) != v["text"]):
                raise ValueError("Unverified semantic selection")
            self.add(i,v["role"],*span(v),"model",HOLD if v["pending"] else APPLY,
                     "uncertain_scope" if v["pending"] else "model_selection")
        # Split coordinated mentions only if both sides are independently typed.
        for group in self.inv["groups"]:
            for slot in self.slots:
                hits = [r for r in self.proposals if r["slot"]==slot and r["candidate"] in
                        [group["parent"],*group["children"]] and r["role"] in ("执行","材料","接收","被处理")]
                if not hits:
                    continue
                roles = {r["role"] for r in hits}
                if group["logic"]=="review" or len(roles)>1 or any(r["status"]==HOLD for r in hits):
                    for r in hits:
                        decide(r,HOLD,"mixed_combination")
                    continue
                role = hits[0]["role"]
                for h in hits:
                    if h["candidate"]==group["parent"]:
                        decide(h,EXCLUDE,"preserve_as_group")
                self.sets.append(dict(slot=slot,role=role,**group))
                for child in group["children"]:
                    c = self.inv["candidates"][child]
                    if not any(r["candidate"]==child for r in hits):
                        self.add(slot,role,*span(c),"coordination")
        for i,h in self.slots.items():
            # Earlier literal evidence is a lead, never a reason to assign a different occurrence.
            for c in self.inv["candidates"].values():
                for slot,role in c["seeds"]:
                    if slot != i or role=="限定":
                        continue
                    if any(r["slot"]==i and r["role"]==role and r["text"]==c["text"]
                           for r in self.proposals):
                        continue
                    if any(r["slot"]==i and overlaps(r,c) and (r["role"]==role or
                           role in ("接收","被处理","时间","材料","依据")) for r in self.proposals):
                        continue
                    if role == "条件" and c["end"]<=h["start"] and not CLAUSE.search(
                            self.text(h["target"],c["end"],h["start"])) and c["text"].endswith(("时","的","后")):
                        self.add(i,role,*span(c),"prior",APPLY,"local_condition")
                    else:
                        self.add(i,role,*span(c),"prior",HOLD,"not_confirmed")

    def boundary(self,r):
        h = self.slots[r["slot"]]
        seg = self.src[h["target"]]
        off, t = seg["start"], seg["text"]
        x,y = r["start"]-off,r["end"]-off
        role, word = r["role"], r["text"]
        if role == "时间":
            x,y = clock.time_boundaries(t,x,y)
        if role=="材料":
            prefix = next((v for v in self.fact(r["slot"])["fact"]["qualifiers"]
                           if len(v)>1 and t[:x].endswith(v+"的") and not re.search("[，。；、]|应当|不得",v)),None)
            title = re.fullmatch(r"(?:加盖|经|已|附有|由)[^《]{1,50}的(《[^》]+》)",word)
            if title:
                r["qualifier"] = word[:title.start(1)]
                x += title.start(1)
            elif word.startswith("在") and word.endswith("中") and rc.DOCUMENT.search(word[1:-1]):
                x,y = x+1,y-1
            elif word.endswith(("情况","情况说明如下","规定","业务内容")) and not rc.DOCUMENT.search(word):
                r["role"]="内容"
            elif word.endswith(("标志","装置","设备","设施","航空器","货物")):
                r["role"]="对象"
            elif prefix and rc.DOCUMENT.search(word) and not word.startswith("《"):
                x -= len(prefix)+1
        if role=="条件" and word.endswith("方可") and len(word)>2:
            y -= 2
        if (x+off,y+off)!=span(r):
            r["original"] = dict(start=r["start"],end=r["end"],text=r["text"])
            r.update(start=x+off,end=y+off,text=t[x:y],reason="canonical_boundary",
                     candidate=self.by_loc.get((r["target"],x+off,y+off)))

    def semantic(self,r,peers):
        h = self.slots[r["slot"]]
        key, verb = h["target"], h["verb"]
        seg = self.src[key]
        off,t = seg["start"],seg["text"]
        x,y = r["start"]-off,r["end"]-off
        a,b = h["start"]-off,h["end"]-off
        role = r["role"]
        between = t[min(b,y):max(x,a)] if b<=x or y<=a else ""
        left = t[max(0,x-12):x]
        right = t[y:y+16]
        if role in clock.TEMPORAL:
            containers = {k:[(j["start"]-off,j["end"]-off) for j in peers
                              if j["role"]==k and j["status"]==APPLY] for k in ("材料","条件")}
            kind, host = clock.classify(t,x,y,verb,a,b,role,containers)
            r["role"] = kind
            r["timing"] = clock.structured(r["text"],kind,verb)
            if kind!="时间":
                r["host_type"] = {"材料时间":"material","状态时间":"condition",
                                  "内层时间":"embedded_action","延续":"aspect"}[kind]
                if host:
                    r["host_span"] = [off+host[0],off+host[1]]
                r["reason"]="non_deadline"
                if not host and kind in ("内层时间","材料时间","状态时间"):
                    decide(r,HOLD,"missing_time_host")
            elif word_is_anchor(r["text"],right):
                decide(r,EXCLUDE,"partial_time_anchor")
            elif not rc.CLOCK.search(r["text"]) and not re.search("期|有效|之前|以后|之日|届满",r["text"]):
                decide(r,HOLD,"unclear_time")
        if role in ("接收","被处理"):
            if left.endswith(("会同","协同","联合","配合")):
                r.update(role="协作",reason="joint_participant")
            elif left.endswith(("通过","经由")) or r["text"].endswith("信息系统"):
                r.update(role="渠道",reason="channel")
            elif h["kind"]=="后果":
                r.update(role="被处理",reason="consequence_target")
            elif left.endswith(("由","另由","改由")):
                decide(r,EXCLUDE,"agent_not_recipient")
            elif role=="被处理" or verb not in TRANSMIT:
                if left.endswith("向") and role=="接收":
                    decide(r,HOLD,"unknown_transfer")
                else:
                    r.update(role="对象",reason="not_delivery")
        if role == "条件":
            if verb in ("小于","大于","低于","高于","超过","少于") and r["text"].startswith("距离"):
                r.update(role="限定",reason="comparison_basis")
            elif actions.TRIGGER.fullmatch(r["text"].removesuffix("的")):
                r.update(role="范围",reason="list_operator")
            elif any(v["role"]=="时间" and v["status"]==APPLY and contains(v,r)
                     and (v["end"]>r["end"] or v["start"]<r["start"]) and
                     re.search(r"后|之日",r["text"]) for v in peers):
                r.update(role="范围",reason="time_anchor")
            elif any(v["role"] in ("接收","材料","被处理") and contains(v,r)
                     and v["status"]==APPLY and v["end"]>r["end"] for v in peers):
                r.update(role="范围",reason="noun_modifier")
            elif r["text"].startswith(("以确保","以便","为了","根据","依据","依照")):
                r.update(role="依据" if r["text"].startswith(("根据","依据","依照")) else "内容",
                         reason="basis_or_purpose")
            elif r["text"].startswith("按照") and r["text"].endswith(("范围","规定","要求")):
                r.update(role="依据",reason="basis")
            elif re.fullmatch(r"(?:不?[高低大小]于|超过|至少|不得小于|每隔|从).*(?:米|吨|千克|高度|开始)|擅自|[及并或]",r["text"]):
                r.update(role="限定",reason="modifier")
        if role=="执行" and (left.endswith(("加盖","盖有","向","通过","经由","会同")) or
                re.match(r"(?:的)?(?:印章|公[—-]*章)",right)):
            decide(r,EXCLUDE,"not_agent")
        if r["status"]==APPLY and role=="执行" and x>=b and not re.search(r"(?:由|为|是)$",left):
            decide(r,HOLD,"postposed_agent")
        if r["role"]=="协作":
            r.update(reason="collaboration_only")
        if r["status"]==EXCLUDE:
            return
        if r["role"] in ("执行","接收","时间","条件","例外","材料","协作","被处理","渠道","对象"):
            heading = (y<=a and re.search(r"(?:应当|必须|不得|可以)[：:]\s*[（(]",between)
                       and not re.search(r"[。！？]",between))
            enumerated = (x>=b and re.match(r"[^。；]{0,30}[：:]\s*[（(]",between)
                          and role in ("材料","条件","例外"))
            if (role=="执行" and re.search("履行(?:以下|下列)程序",between)
                    and any(v["role"]=="执行" and v["start"]>r["start"] and v["end"]<=h["start"] for v in peers)):
                decide(r,EXCLUDE,"local_actor_override")
            elif not heading and not enumerated and re.search(r"[。！？\n]|[；;]\s*[（(]",between):
                alternative = any(s["role"]==role and s["text"]==r["text"] and s["start"]!=r["start"]
                                  and s["end"]<=h["start"] and not CLAUSE.search(t[s["end"]-off:a]) for s in peers)
                decide(r,EXCLUDE if alternative else HOLD,"cross_sentence")
            elif not heading and not enumerated and re.search("[；;]",between):
                if role not in ("执行","条件") or not re.search(r"[；;](?:经|情节|属于|造成)",between):
                    decide(r,HOLD,"cross_branch")
            if role=="时间" and re.search(r"(?:另由|改由|并由|但(?:是)?|除外|经批准后)",between):
                decide(r,HOLD,"changed_scope")
            if role=="时间" and any(v["target"]==key and v["start"]>=r["end"] and v["end"]<=h["start"]
                                    and v["verb"] in ("要求","责令") for v in self.slots.values()):
                decide(r,HOLD,"nested_scope")

    def reduce(self,i,rows):
        head = self.slots[i]
        for r in rows:
            if r["status"]!=APPLY:
                continue
            if r["role"]=="执行" and any(v["role"]=="协作" and span(v)==span(r)
                                         and v["status"]==APPLY for v in rows):
                decide(r,HOLD,"joint_responsibility_unclear")
            if r["role"]=="时间" and any(v["role"] in ("状态时间","内层时间","材料时间")
                                         and v["status"]==APPLY and contains(v,r) for v in rows):
                decide(r,EXCLUDE,"subordinate_time")
        # One occurrence per meaning. Repeated literals require local syntactic support.
        groups = defaultdict(list)
        for row in rows:
            if row["status"] == APPLY:
                groups[(row["role"],row["text"])].append(row)
        for (role,word), choices in groups.items():
            if len(choices)<2:
                continue
            def score(v):
                x,y = span(v)
                before = y<=head["start"]
                distance = min(abs(head["start"]-y),abs(x-head["end"]))
                prior = self.text(v["target"], max(self.src[v["target"]]["start"],x-3),x)
                preferred = int((role=="接收" and prior.endswith("向")) or
                                (role=="执行" and prior.endswith("由")) or
                                (role=="材料" and x>=head["end"]) or
                                (role=="时间" and before))
                return preferred, -distance
            choices.sort(key=score,reverse=True)
            tie = (len({span(v) for v in choices if score(v)==score(choices[0])})>1)
            if tie:
                for v in choices:
                    decide(v,HOLD,"ambiguous_occurrence")
                continue
            winner = choices[0]
            for other in choices[1:]:
                if other.get("qualifier"):
                    winner.update(qualifier=other["qualifier"],original=other["original"])
                decide(other,EXCLUDE,"duplicate_or_other_occurrence")
        for r in rows:
            if r["status"] != APPLY:
                continue
            if r["role"] in ("条件","材料","时间","状态时间","材料时间"):
                longer = [s for s in rows if s["role"]==r["role"] and s["status"]==APPLY
                          and contains(s,r) and span(s)!=span(r)]
                if longer:
                    decide(r,EXCLUDE,"covered_by_full_phrase")
        # Contiguous qualifications of the same object may form one coordinated preamble.
        parts = sorted([r for r in rows if r["status"]==APPLY and r["role"]=="条件"
                        and r["end"]<=head["start"]],key=span)
        if len(parts)>1 and all(self.text(head["target"],u["end"],v["start"]) in ("，",",","、")
                                for u,v in zip(parts,parts[1:]) if u["end"]<=v["start"]) and all(
                                    u["end"]<=v["start"] for u,v in zip(parts,parts[1:])):
            joined = self.text(head["target"],parts[0]["start"],parts[-1]["end"])
            if (parts[0]["text"].startswith("对") and all(
                    re.search(r"(?:航空器|单位|人员|机场|设施|企业|机构|设备|船舶|车辆)$",v["text"]) for v in parts)
                    or (rc.PERSON.search(parts[0]["text"]) or parts[0]["text"].endswith(("航空器","设备","车辆")))
                    and parts[-1]["text"].endswith(("的","时")) and "或者" in joined):
                obj = self.add(i,"条件",parts[0]["start"],parts[-1]["end"],"syntax",APPLY,"joint_scope")
                obj["components"]=[list(span(v)) for v in parts]
                for v in parts:
                    decide(v,EXCLUDE,"within_scope_list")
                rows.append(obj)

    def share(self):
        # Candidate propagation is field-specific and one-hop only.
        snapshot = {i:[r for r in rows if r["status"]==APPLY] for i,rows in self.by_slot.items()}
        for i,h in self.slots.items():
            local = snapshot.get(i,[])
            for j,other in self.slots.items():
                if i==j or h["target"]!=other["target"] or h["end"]>other["start"]:
                    continue
                shared = set(self.fact(i)["action"]["group_ids"]) & set(self.fact(j)["action"]["group_ids"])
                group = next((self.groups[k] for k in sorted(shared) if self.groups[k]["axis"]=="actions"),None)
                if not group or group["logic"] in ("unresolved","any"):
                    continue
                gap = self.text(h["target"],h["end"],other["start"])
                if BREAK.search(gap) or re.search(r"[；;：:]|另行|转由|改为",gap):
                    continue
                dest = snapshot.get(j,[])
                actors = lambda rows:{r["text"] for r in rows if r["role"]=="执行"}
                same = bool(actors(local) and actors(local)==actors(dest))
                tight = bool(re.fullmatch(r"和|及|、|或者|并|与",gap))
                for r in local:
                    role = r["role"]
                    if role not in ("条件","时间","接收","材料","例外"):
                        continue
                    if role!="材料" and r["end"]>h["start"]:
                        continue
                    prior = [v for v in dest if v["role"]==role]
                    bound = [v for v in prior if span(v)==span(r)]
                    if prior and not bound:
                        continue
                    allow = False
                    if role=="条件":
                        lead = self.text(h["target"],r["end"],h["start"])
                        allow = tight or (same and bool(re.match("[，,]",lead) or
                                                         re.search(r"的$|时$|后$",r["text"])))
                    if role=="时间":
                        simultaneous = re.search("同时",gap) or other["verb"] in ("抄送","转送")
                        allow = (tight or (same and simultaneous)) and not re.search(r"将|时|后|方可",gap.replace("同时",""))
                    if role=="接收":
                        allow = same and other["verb"] in TRANSMIT and re.search("并|同时",gap) and not re.search("向|另",gap)
                    if role=="材料":
                        allow = same and other["verb"] in ("抄送","转送","转交") and r["end"]<=other["start"]
                    if bound:
                        if role=="时间" and not allow:
                            for v in bound:
                                decide(v,HOLD,"uncertain_shared_time")
                        elif role in ("例外","材料","接收") and not allow and not tight:
                            for v in bound:
                                decide(v,HOLD,"uncertain_shared_role")
                        continue
                    if role=="时间" and not allow and (r["text"]=="定期" or not re.search(
                            r"并|和|以及|同时|、",gap)):
                        continue
                    if role=="例外" or (not allow and role!="时间"):
                        continue
                    if any(z["role"]==role and span(z)==span(r) for z in self.by_slot[j]):
                        continue
                    d = self.add(j,role,*span(r),"shared",APPLY if allow else HOLD,
                                 "same_group" if allow else "uncertain_shared_time")
                    if "timing" in r:
                        d["timing"]=r["timing"]
                    d["from_action"]=h["action_id"]
                    self.by_slot[j].append(d)

    def check_inheritance(self):
        # Do not let a model skip the nearest predicate and put its deadline on a later one.
        for r in self.proposals:
            if r["status"]!=APPLY or r["role"]!="时间" or r["origin"]=="shared":
                continue
            head = self.slots[r["slot"]]
            preceding = [i for i,h in self.slots.items() if h["target"]==head["target"]
                         and r["end"]<=h["start"] and h["end"]<=head["start"]]
            if not preceding:
                continue
            previous = max(preceding, key=lambda i:self.slots[i]["end"])
            gap = self.text(head["target"],self.slots[previous]["end"],head["start"])
            inherited = any(d["status"]==APPLY and d["role"]=="时间" and span(d)==span(r)
                            for d in self.by_slot[previous])
            agents = lambda i:{v["text"] for v in self.by_slot[i] if v["role"]=="执行" and v["status"]==APPLY}
            left,right = agents(previous),agents(r["slot"])
            if not inherited or (left and right and left!=right) or re.search("另由|改由|并由|但是|方可",gap):
                decide(r,HOLD,"unconfirmed_inheritance")

    def run(self,selected):
        self.gather(selected)
        for r in self.proposals:
            self.by_slot[r["slot"]].append(r)
            if r["status"]==APPLY:
                self.boundary(r)
        for i,rows in self.by_slot.items():
            for r in rows:
                if r["status"]==APPLY:
                    self.semantic(r,rows)
            self.reduce(i,rows)
        self.share()
        self.check_inheritance()
        return self.proposals


def word_is_anchor(text, next_text):
    return text.endswith(("后","之日起")) and re.match(rc.DURATION,next_text)
