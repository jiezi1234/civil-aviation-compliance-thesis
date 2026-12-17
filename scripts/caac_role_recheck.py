"""Evidence-gated review of role decisions. The frozen v4 pass is kept replayable."""
from collections import defaultdict
from copy import deepcopy
import re

import caac_role_links as links
import caac_role_scope as scope
import caac_role_candidates as rc

MODAL = r"(?:应当|必须|不得|应|可以|须)"
CUT = re.compile(r"[。！？；;\n]")
SWITCH = re.compile(r"另由|改由|并由|转由|交由|但(?:是)?|除非|除外|另行|方可|[；;。！？\n]")
ADDRESS = re.compile(r"(?:旅客|乘客|公众|用户|当事人|申请人|收件人|持证人|负责人|机关|局|" + rc.PARTY + r")$")
SPEECH = {"通告","说明","解释","告知","通报","通知","报告","传达","宣告","公示","答复","回复","披露"}
LIST_ITEM = re.compile(r"[（(](?:[一二三四五六七八九十百]+|\d+|[a-zA-Z])[）)]")
LIST_HEAD = re.compile(r"(?:遵守|符合|满足|履行|执行|承担|落实|遵循)(?:下列|以下)"
                       r"(?:安全|管理|技术)?(?:要求|规定|义务|职责|事项|责任|程序|原则|条件)[：:]\s*$")
BRANCH = re.compile(r"(?:情节(?:特别)?严重|逾期(?:仍)?未(?:改正|整改|履行)|拒不(?:改正|整改)|"
                    r"(?:尚未|未|已经|已)?造成(?:严重)?(?:危害)?后果|有违法所得)的[，,]")
TIME_WORD = re.compile(r"(?:尽早|尽快|及早|尽速|尽可能早)(?:提前)?")
NEED = re.compile(r"(?:根据|视)(?:实际|工作|业务|运行|安全管理)?需要")
CONFLICT = re.compile(r"(?:另由|改由|并由|转由|交由|但是|除非|若|如果|[，,、]\s*由|"
                      r"(?:机关|局|方|员|者|人|" + rc.PARTY + r")" + MODAL + r"|"
                      r"[，,）)][^\s，,。；;、]{1,25}" + MODAL + r")")


def key(row):
    return row["slot"],row["role"],row["start"],row["end"]


class Review:
    """Read the first-pass decisions only. A rescue never licenses another rescue."""
    def __init__(self,job,inv,rows,selected,decisions):
        self.src = links.p.targets(job)
        self.inv = inv
        self.slots = inv["slots"]
        self.facts = {f["fact_id"]:f["fact"] for f in rows}
        self.rows = defaultdict(list)
        for d in decisions:
            self.rows[d["slot"]].append(d)
        self.confirmed = {key(r) for r in selected if not r["pending"]}
        self.uncertain = {(r["slot"],r["role"]) for r in selected if r["pending"]}

    def selected(self,d,role):
        return (d["origin"]=="model" and (d["slot"],role,*scope.span(d)) in self.confirmed
                and (d["slot"],role) not in self.uncertain)

    def anchors(self,d):
        """Earlier, originally active links to the exact same occurrence."""
        h = self.slots[d["slot"]]
        for j,prev in self.slots.items():
            if (prev["target"]==h["target"] and prev["kind"]==h["kind"] and
                    d["end"]<=prev["start"] and prev["end"]<=h["start"] and any(
                        v["status"]==scope.APPLY and v["role"]==d["role"] and scope.span(v)==scope.span(d)
                        for v in self.rows[j])):
                yield j,prev

    def active(self,slot,role):
        return {scope.span(v) for v in self.rows[slot] if v["role"]==role and v["status"]==scope.APPLY}

    def local_actor(self,d,t,a):
        # Require a unique clause-initial subject + modal, not an earlier namesake or an object.
        offset = max((m.end() for m in CUT.finditer(t,0,a)),default=0)
        local = t[offset:a]
        pattern = r"(?:^|[，,])\s*("+re.escape(d["text"])+r")(?="+MODAL+r")"
        hits = list(re.finditer(pattern,local))
        if len(hits)!=1 or local.count(d["text"])!=1:
            return None
        m = hits[0]
        tail = local[m.end(1):]
        if SWITCH.search(tail) or CONFLICT.search(tail) or re.search(r"责令|要求|委托|指派|被|由|改为",tail):
            return None
        if re.search(r"在[^，,]*时[，,]?$",tail):
            return None
        return offset+m.start(1)

    def address(self,d,t,x,y,a,off):
        h = self.slots[d["slot"]]
        if (h["kind"]!="要求" or h["verb"] not in SPEECH or x<1 or t[x-1]!="向"
                or t[:x].endswith(("面向","转向","朝向","方向"))
                or not ADDRESS.search(d["text"]) or re.search(r"[，,；;。！？\n]|通过|经由|系统|平台",d["text"])):
            return False
        gap = t[y:a]
        if not gap:
            return True
        for j,prev in self.anchors(d):
            if (prev["verb"] in SPEECH and prev["start"]==y+off and
                    re.fullmatch("并|并且|和|及|、|并同时",t[prev["end"]-off:a]) and
                    self.active(d["slot"],"执行") and self.active(d["slot"],"执行")==self.active(j,"执行")):
                return True
        return False

    def list_actor(self,d,t,x,y,a):
        # A modal alone does not start a list. Require a governing heading, a number
        # and an independent initial action pass that also selected this actor.
        h = self.slots[d["slot"]]
        if h["kind"]!="要求" or d["text"] not in self.facts[h["fact_id"]]["actors"]:
            return False
        middle = t[y:a]
        item = LIST_ITEM.search(middle)
        if not item or not re.match(MODAL,middle):
            return False
        head,body = middle[:item.start()],middle[item.start():]
        if (not LIST_HEAD.search(head) or SWITCH.search(head.rstrip()) or CONFLICT.search(head)
                or re.search(r"[。！？：:]|[；;]\s*(?![（(\s])",body) or CONFLICT.search(body)):
            return False
        if not re.search(r"(?:^|[，,　\n]|第.{1,12}条)\s*$",t[:x]):
            return False
        for line in re.split(r"[；;]\s*|\n+",body):
            if line.strip() and not LIST_ITEM.match(line.lstrip()):
                return False
        if re.search(r"(?:[，,）)]\s*[^，,；;。！？\n]{0,16}"+rc.PARTY+r")$",body):
            return False
        # Avoid attaching responsibility to a nominal complement instead of a predicate.
        if re.search(r"(?:开展|进行|实施|组织|负责|要求|委托|由|通过|对)$",body):
            return False
        return not re.search(r"(?:^|[，,）)])\s*(?:由|对|若|如|除|另|但)",body)

    def continued(self,d,t,y,a,off):
        """One adjacent sentence, explicit continuation, same re-stated subject."""
        if not d["text"].endswith(("时","期间","情况下")):
            return False
        pieces = re.split(r"[。！？]",t[y:a])
        lead = re.match(r"\s*同时[，,]",pieces[1]) if len(pieces)==2 else None
        if not lead:
            return False
        if re.search(r"[；;]|另由|但|如果|[，,]当|除非|方可|另行|(?:时|后|的)[，,]",pieces[1][lead.end():]):
            return False
        boundary = y+len(pieces[0])
        for j,prev in self.anchors(d):
            if prev["end"]-off>boundary:
                continue
            for agent in self.rows[j]:
                if agent["role"]!="执行" or agent["status"]!=scope.APPLY:
                    continue
                new = self.local_actor(agent,t,a)
                if new is None or not re.match(r"\s*同时[，,]\s*"+re.escape(agent["text"])+MODAL,pieces[1]):
                    continue
                if any(v["role"]=="执行" and v["text"]==agent["text"] and
                       self.selected(v,"执行") and (v["status"]==scope.APPLY and v["start"]==new+off
                        or v["status"]==scope.HOLD and v["reason"]=="cross_sentence")
                       for v in self.rows[d["slot"]]):
                    return True
        return False

    def consequence(self,d,t,x,y,a,off):
        h = self.slots[d["slot"]]
        if h["kind"]!="后果" or d["role"] not in ("执行","被处理"):
            return False
        if d["role"]=="执行" and (x==0 or t[x-1]!="由"):
            return False
        chunks = re.split("[；;]",t[y:a])
        if len(chunks)<2 or re.search(r"[。！？\n]",t[y:a]) or not any(
                prev["end"]-off<=y+len(chunks[0]) for j,prev in self.anchors(d)):
            return False
        # Only a contiguous sequence of sanction subcases, not a generic semicolon.
        for n,part in enumerate(chunks[1:],1):
            m = BRANCH.match(part)
            if not m or re.search(r"由|另行|但|除外|对于|改为|[：:]",part):
                return False
            if n==len(chunks)-1 and part[m.end():] not in ("","可以","应当","予以","并"):
                return False
        # A different party or a new enforcement body may be named without 由.
        return not any(re.search(r"(?:局|机关|方|人|"+rc.PARTY+r")(?:应当|可以|责令|给予|予以|处以|没收)",v)
                       for v in chunks[1:])

    def resolve(self,d):
        h = self.slots[d["slot"]]
        seg = self.src[h["target"]]
        off,t = seg["start"],seg["text"]
        x,y = d["start"]-off,d["end"]-off
        a,b = h["start"]-off,h["end"]-off
        role,why = d["role"],d["reason"]
        need = (role=="依据" and d["status"]==scope.APPLY and why=="basis_or_purpose"
                and NEED.fullmatch(d["text"]))
        if need:
            role = "条件"
        elif d["status"]!=scope.HOLD:
            return
        if (not self.selected(d,role) or y>a or d["target"]!=h["target"] or
                t[x:y]!=d["text"] or t[a:b]!=h["verb"] or d.get("host_type")!="action"):
            return
        peers = self.rows[d["slot"]]
        if any(v is not d and v["status"]!=scope.EXCLUDE and
               ((v["role"]==role and (role!="被处理" or scope.overlaps(d,v))) or
                (scope.span(d)==scope.span(v) and v["role"] in ("执行","协作","渠道","接收","被处理","对象")))
               for v in peers):
            return
        local = t[y:a]
        start = x
        if need and re.fullmatch(r"[，,]?(?:可以|应当|及时|适时)?",local) and not t[y:].startswith(("的","情况","提供的")):
            reason = "necessity_condition"
        elif role=="接收" and why=="unknown_transfer" and self.address(d,t,x,y,a,off):
            reason = "explicit_addressee"
        elif (role=="时间" and why=="unclear_time" and h["kind"]=="要求" and TIME_WORD.fullmatch(d["text"])
              and re.fullmatch(r"(?:(?:向|与|同|对)[^，。；、\n]{1,20}?)?(?:进行|予以)?",local)
              and not re.search("责令|要求|委托|应当由|按照|以便",local)
              and not any(v["target"]==h["target"] and d["end"]<=v["start"]<h["start"]
                          for v in self.slots.values())):
            reason = "explicit_urgency"
        elif role=="执行" and why=="cross_sentence" and h["kind"]=="要求":
            here = self.local_actor(d,t,a)
            if here is not None and here>y and not any(v["slot"]==d["slot"] and
                    v["role"] in ("接收","协作","对象","被处理") and v["start"]==off+here for v in peers):
                start,reason = here,"local_subject"
            elif self.list_actor(d,t,x,y,a):
                reason = "numbered_duty"
            else:
                return
        elif (role=="条件" and why=="cross_sentence" and h["kind"]=="要求"
              and self.continued(d,t,y,a,off)):
            reason = "explicit_continuation"
        elif why=="cross_branch" and self.consequence(d,t,x,y,a,off):
            reason = "sanction_continuation"
        else:
            return
        # Retain provenance of every change, including a pointer to the discarded occurrence.
        old = {k:d[k] for k in ("status","reason","role","start","end","role_id","evidence_id") if k in d}
        result = deepcopy(d)
        end = start+len(d["text"])
        if t[start:end]!=d["text"]:
            raise ValueError("Incorrect new occurrence")
        result.update(role=role,start=off+start,end=off+end,status=scope.APPLY,reason=reason,
                      recheck=dict(previous=old,support=[off+(start-1 if role=="接收" else start),off+b]))
        if start!=x:
            result["candidate"] = next((n for n,c in self.inv["candidates"].items()
                    if c["target"]==d["target"] and scope.span(c)==scope.span(result)),None)
        if role=="时间":
            result["timing"]["kind"]="timely"
        return result

    def apply(self,decisions,groups):
        changes = {}
        for n,d in enumerate(decisions):
            new = self.resolve(d)
            if new:
                changes[n] = new
        # Do not reinstate a subset of coordinated parties or move a member out of its group.
        for group in groups:
            members = {n for n,d in enumerate(decisions)
                       if d["action_id"]==group["action_id"] and d["role"]==group["role"]
                       and d["candidate"] in group["children"]}
            if (group["logic"]=="review" or any(n not in changes and decisions[n]["status"]!=scope.APPLY
                    or n in changes and changes[n]["candidate"]!=decisions[n]["candidate"] for n in members)
                    or {decisions[n]["candidate"] for n in members}!=set(group["children"])):
                for n in members:
                    changes.pop(n,None)
        return [changes.get(n,d) for n,d in enumerate(decisions)]


def build(plan,base,records):
    """Drop-in entry for complete, verified role records. No calls, propagation or label input."""
    result = links.build(plan,base,records)
    result["version"]="roles-v6"
    idx = links.ev.Index(links.prior.source_rows(plan))
    by_job = defaultdict(list)
    by_fact = defaultdict(list)
    groups = defaultdict(list)
    for f in base["facts"]:
        by_job[f["job_id"]].append(f)
    for d in result["role_decisions"]:
        by_fact[d["fact_id"]].append(d)
    for g in result["role_groups"]:
        groups[g["action_id"]].append(g)
    positions = {f["fact_id"]:i for i,f in enumerate(result["facts"])}
    decisions = []
    for (job,sid),rec in zip(plan,records,strict=True):
        rows = by_job[job["job_id"]]
        inv = rc.inventory(job,rows)
        original = [v for f in rows for v in by_fact[f["fact_id"]]]
        engine = Review(job,inv,rows,rec["links"],original)
        revised = engine.apply(original,[g for h in inv["slots"].values() for g in groups[h["action_id"]]])
        decisions.extend(revised)
        for slot,h in inv["slots"].items():
            local = [d for d in revised if d["slot"]==slot]
            if not any("recheck" in d for d in local):
                continue
            pos = positions[h["fact_id"]]
            old = result["facts"][pos]
            seg = engine.src[h["target"]]
            idx.bind(seg)
            f = deepcopy(next(v for v in rows if v["fact_id"]==h["fact_id"]))
            links.bind(idx,seg,f,local,groups[h["action_id"]])
            # The role pass must never remove independent action / condition-group warnings.
            for warning in old["remaining"]:
                if warning not in f["remaining"] and warning!="partial_role_group" and not re.fullmatch(
                        r"(actors|recipients|conditions|times)\[\d+\]",warning):
                    f["remaining"].append(warning)
            # Recovering an edge does not verify the other fields of a withheld action.
            if old["status"]=="hold" and not f["remaining"]:
                f["remaining"].append("recheck_action_pending")
                f["previous_hold_reasons"]=list(old["remaining"])
            if f["remaining"]:
                f["status"]="hold"
            for d in local:
                if "recheck" in d:
                    proof = idx.add(seg,d["recheck"]["support"])
                    d["recheck"]["evidence_id"] = proof
                    f["scope_evidence"] = sorted(set(f["scope_evidence"]+[proof]))
                    f["evidence_ids"] = sorted(set(f["evidence_ids"]+[proof]))
            result["facts"][pos] = f
    links.ev.check(len(decisions)==len(result["role_decisions"]),"Role count changed")
    links.ev.check(all(result["spans"].get(k,v)==v for k,v in idx.spans.items()),"Conflicting spans")
    result["spans"].update(idx.spans)
    result["role_decisions"] = decisions
    return result
