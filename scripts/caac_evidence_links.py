"""Same-article evidence links for guarded facts. No model requests or graph publication."""
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import tempfile

import caac_fact_graph as graph
import caac_prompt_pilot as pilot

OUT = pilot.DATA / "batch-dev-context-v1"
FIELDS = ("focus", *pilot.LISTS)
LABELS = dict(focus="动作",actors="主体",recipients="接收方或对象",materials="材料",conditions="条件",
              exceptions="例外",times="时间",qualifiers="限定",channel="渠道",scope="范围",objects="技术对象")
STATUS = dict(direct="单段可定位",multi="多段支持待核",hold="关联待判",quarantine="隔离")
RULES = {
    "retention":"同一义务的保存动作紧接保存期，只沿用前一动作的唯一主体，不传递办理期限或起算日。",
    "report_form":"前句明确表单与报送系统，后句以系统不可用或恢复为条件，沿用同一表单。",
    "system":"该系统指向同一报送流程中唯一明示的信息系统。",
    "alias":"前文括号明确了申请企业的简称，两个名称指向同一申请者。",
    "possessive":"“其本国政府”中“其”回指申请者，执行指定的政府与被指定企业分开。",
    "exception":"“在此情况下”承接同一分项前句明确列出的除外情形。",
    "opening":"适用同一编号分项的起始范围，遇到下一分项停止。",
    "alternative":"紧邻的如果、那么结构给出替代路径，需连同替代要求读取。",
    "trigger":"替代要求承接前置的如果条件，仍受本分项范围限制。",
    "parallel":"同句列出并列机关与两种方式。仅记录机关集合，逐一对应仍待核。",
    "application":"条件限定当前申请。申请方不自动视作接收机关。",
    "sanction":"前一分句列出处理机关。分号后新增处罚条件，实施者仍须复核。",
    "amount":"动作的两个部分之间是连续金额，分别记录动作与金额位置。",
    "same_noun":"“该”后名词与前文违法主体的原称一致。",
    "previous_scope":"前款指向紧邻的完整范围条款，保留列举和括号内的局部例外。",
    "unresolved":"没有唯一且符合句式和范围的先行语，不自动绑定。",
}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def occurrences(text, value, lo, hi):
    if not value.strip():
        return []
    pos, hits = text.find(value,lo,hi), []
    while pos >= 0:
        hits.append((pos,pos+len(value)))
        pos=text.find(value,pos+1,hi)
    return hits


def values(fact):
    for key in FIELDS:
        items = [fact[key]] if key=="focus" else fact[key]
        for i,term in enumerate(items):
            yield f"{key}[{i}]",term


class Index:
    """Coordinates are zero-based Unicode offsets with an exclusive right endpoint."""
    def __init__(self, sources):
        self.sources=sources
        self.spans={}
        for unit,r in sources.items():
            check(unit==r["unit_id"] and pilot.sha(r["body_text"].encode())==r["body_sha256"],"Stale source")

    def bind(self, seg):
        row=self.sources[seg["unit_id"]]
        a,b=seg["start"],seg["end"]
        check(row["doc_version_id"]==seg["doc_version_id"] and row["body_sha256"]==seg["body_sha256"]
              and 0<=a<b<=len(row["body_text"]) and row["body_text"][a:b]==seg["text"],"Wrong target version")
        return row["body_text"]

    def add(self, seg, interval):
        a,b=interval
        check(seg["start"]<=a<b<=seg["end"],"Span crosses target")
        u=seg["unit_id"]
        r=self.sources[u]
        sid=graph.uid("span",graph.DATASET,u,r["body_sha256"],a,b)
        if sid not in self.spans:
            locator=dict(source_url=r["url"],file_sha256=r["file_sha256"],path=r["path"])
            if r["page_start"]:
                locator.update(page_start=r["page_start"],page_end=r["page_end"])
            span=dict(evidence_id=sid,dataset_id=graph.DATASET,unit_id=u,body_sha256=r["body_sha256"],
                      start_offset=a,end_offset=b,quote=r["body_text"][a:b],source_locator=locator)
            graph.fields(span,graph.FIELDS["structures"]["EvidenceSpan"])
            self.spans[sid]=span
        return sid


class Resolve:
    def __init__(self, index, seg, guarded, siblings):
        self.index,self.seg,self.item = index,seg,guarded
        self.text=index.bind(seg)
        self.f=guarded["fact"]
        self.siblings=siblings
        self.roles=defaultdict(list)
        self.links=[]
        self.missing={}
        self.bound=set()

    def span(self, interval, role):
        sid=self.index.add(self.seg,interval)
        if sid not in self.roles[role]:
            self.roles[role].append(sid)
        return sid

    def link(self,key,rule,mention,source,context=None,*,candidate=False,parts=()):
        # Only exact matching field terms or explicitly split verbs can fill a missing field.
        if key in self.missing:
            if parts:
                check("".join(self.text[a:b] for a,b in parts)==self.missing[key],"Wrong multipart value")
                check(all(source[0]<=a<b<=source[1] for a,b in parts)
                      and all(x[1]<=y[0] for x,y in zip(parts,parts[1:])),"Overlapping parts")
            else:
                check(self.text[slice(*source)]==self.missing[key],"Wrong support text")
        state="candidate" if candidate else "linked"
        link=dict(field=key,rule=rule,reason=RULES[rule],status=state,
                  mention_id=self.span(mention,"candidate_mention" if candidate else "mention"),
                  source_id=self.span(source,"candidate" if candidate else "antecedent"),
                  context_id=self.span(context,"candidate_context" if candidate else "context") if context else None,
                  part_ids=[self.span(pair,"action_part") for pair in parts])
        self.links.append(link)
        if not candidate:
            self.bound.add(key)

    def previous(self):
        """Never borrow another input window, a quarantined prediction or a different target."""
        for r in self.siblings:
            f=r["fact"]
            s=f.get("source_span")
            if (r["job_id"]!=self.item["job_id"] or r["errors"] or r["route"] in ("quarantine","evidence_hold")
                    or not s or f["target"]!=self.f["target"] or s["end"]>self.a):
                continue
            if (s["unit_id"]==self.seg["unit_id"] and s["body_sha256"]==self.seg["body_sha256"]
                    and self.seg["start"]<=s["start"]<s["end"] and self.text[s["start"]:s["end"]]==f["quote"]):
                yield f,s["start"],s["end"]

    def document_chain(self):
        # A reference to the system and continuity of the report form must both be supported.
        q=self.f["quote"]
        m=re.search(r"该系统",q)
        if (not m or q.count("该系统")!=1 or not re.search("不可用|恢复",q)
                or not re.search("上报|补报|报送",q)):
            return
        choices=[]
        for f,start,end in self.previous():
            if start<self.lo or self.a-end>150 or f["focus"] not in ("上报","报送"):
                continue
            if len(f["materials"])!=1 or not f["materials"][0].endswith(("表","表》","报告")):
                continue
            systems=[t for t in f["qualifiers"] if t.endswith("信息系统") and t in f["quote"]]
            if len(systems)!=1 or f["quote"].count("系统")!=1 or re.search("报告表[、和]|另行|改用",f["quote"]):
                continue
            form=f["materials"][0]
            channel=systems[0]
            x=occurrences(self.text,form,start,end)
            y=occurrences(self.text,channel,start,end)
            if len(x)==len(y)==1 and re.search(r"(使用|通过)[“「]?"+re.escape(channel),f["quote"]):
                choices.append((start,end,form,x[0],y[0]))
        if len(choices)!=1:
            return
        start,end,form,material,system=choices[0]
        gap=self.text[end:self.a]
        if gap and not re.fullmatch(r"当该系统不可用时[，,]可以使用[^。；\n]{1,15}上报[；。]",gap):
            return
        if re.search(r"信息系统|另一|其他系统|报告表|改由|另由|改用|另行|其他材料",gap+q):
            return
        if "系统" in q.replace("该系统","").replace("当系统恢复后",""):
            return
        mention=(self.a+m.start(),self.a+m.end())
        self.link("channel","system",mention,system,(start,end))
        # The omitted object belongs to the reporting verb, never to the pronoun “该系统”.
        action=occurrences(self.text,self.f["focus"],self.a,self.b)
        if self.f["focus"] not in ("上报","补报","报送") or len(action)!=1:
            return
        for key,t in self.missing.items():
            if key.startswith("materials[") and t==form:
                self.link(key,"report_form",action[0],material,(start,end))

    def retention(self):
        if not re.match(r"保存期(?:限)?为",self.f["quote"]):
            return
        options=[]
        for f,start,end in self.previous():
            if (start>=self.lo and self.text[end:self.a] in ("，",",") and f["kind"]=="要求"
                    and f["focus"].endswith("保存") and f["quote"].endswith("保存") and len(f["actors"])==1):
                who=f["actors"][0]
                loc=occurrences(self.text,who,start,end)
                if len(loc)==1 and re.search(re.escape(who)+r"(应当|必须|应)",f["quote"]) and not re.search(
                        r"另由|并由|改由|分别|共同|；|。|，由|，交由|委托|转交",f["quote"]) and not re.search(
                        r"与|和|及|、|或",self.text[start:loc[0][0]]):
                    options.append((who,loc[0],(loc[0][0],end)))
        if len(options)==1:
            who,pos,action=options[0]
            for k,t in self.missing.items():
                if k.startswith("actors[") and t==who:
                    self.link(k,"retention",(self.a,self.a+3),pos,action)

    def alias(self):
        # A declared shorthand and its long form correspond to one party.
        q=self.f["quote"]
        m=re.search(r"对(其)进行指定",q)
        if not m:
            return
        prefix=self.text[self.sentence:self.a]
        terms=[(k,t) for k,t in self.missing.items() if k.startswith("recipients[")]
        if not terms:
            return
        declared=[]
        for k,name in terms:
            match=re.search(re.escape(name)+r"[（(]以下简称[“「]?([^”」）)]+)[”」]?[）)](?=申请)",prefix)
            if match and prefix.count("以下简称")==1 and prefix.count("申请")==1:
                declared.append((name,match))
        if len(declared)!=1 or re.search(r"另一|第三方|申请人变更|以及|其他企业|变更为|转由",prefix):
            return
        name,d=declared[0]
        base=self.sentence+d.start()
        group=(base,self.sentence+d.end())
        locs={name:(base,base+len(name)),d[1]:(self.sentence+d.start(1),self.sentence+d.end(1))}
        if not all(t in locs for k,t in terms):
            return
        for k,t in terms:
            self.link(k,"alias",(self.a+m.start(1),self.a+m.end(1)),locs[t],group)
        if "其本国政府" in q:
            pos=self.a+q.index("其本国政府")
            self.link("possessor","possessive",(pos,pos+1),locs[name],group)

    def technical_scope(self):
        if not self.item["technical"]:
            return
        q=self.f["quote"]
        prefix=self.text[self.lo:self.a]
        # The nearest complete exception in the SAME item is the referent, not a later repeated term.
        if q.startswith("在此情况下"):
            for k,t in self.missing.items():
                if not k.startswith("conditions["):
                    continue
                match=re.search(r"但("+re.escape(t)+r")者除外。$",prefix)
                if match:
                    a=self.lo+match.start(1)
                    self.link(k,"exception",(self.a,self.a+5),(a,a+len(t)),(self.lo,self.a))
        head=re.match(r"[（(]\d+[)）]\s*对于(?P<scope>[^。；，\n]{1,48}的)，",prefix)
        if not head:
            return
        line=self.text[self.lo:self.hi]
        body=line[head.end():]
        branches=re.fullmatch(r"(?P<base>[^。；]+。)(?P<if>如果(?P<cond>[^，。；]+))，(?P<then>那么[^。；]+。)",body)
        if not branches:
            return
        begin=self.lo+head.end()
        def part(name):
            return begin+branches.start(name),begin+branches.end(name)
        branch="base" if (self.a,self.b)==part("base") else "then" if (self.a,self.b)==part("then") else None
        if not branch:
            return
        for k,t in self.missing.items():
            if k.startswith("conditions[") and t==head["scope"]:
                self.link(k,"opening",(self.a,self.b),(self.lo+head.start("scope"),self.lo+head.end("scope")),
                          (self.lo,begin))
            elif branch=="then" and k.startswith("conditions[") and t==branches["cond"]:
                self.link(k,"trigger",(self.a,self.a+2),part("cond"),(part("if")[0],self.b))
            elif branch=="base" and k.startswith("exceptions[") and t==branches["if"]:
                self.link(k,"alternative",(self.a,self.b),part("if"),(part("if")[0],part("then")[1]))


    def parallel(self):
        if not self.f["quote"].startswith("分别"):
            return
        prefix=self.text[self.sentence:self.a]
        if "根据" not in prefix or "申请" not in prefix or not prefix.endswith("，"):
            return
        for key,term in self.missing.items():
            hits=occurrences(self.text,term,self.sentence,self.a)
            if len(hits)!=1:
                continue
            if key.startswith("conditions[") and prefix.endswith(term+"，"):
                self.link(key,"application",(self.a,self.a+2),hits[0],(self.sentence,self.a))
            elif key.startswith(("actors[","recipients[")):
                rule="parallel" if key.startswith("actors[") else "application"
                self.link(key,rule,(self.a,self.a+2),hits[0],(self.sentence,self.a),candidate=True)

    def sanctions(self):
        if self.f["kind"]!="后果":
            return
        q=self.f["quote"]
        for term in self.f["recipients"]:
            if not term.startswith("该") or len(term)<3 or q.count(term)!=1:
                continue
            pos=self.a+q.index(term)
            prior=occurrences(self.text,term[1:],self.sentence,pos)
            if len(prior)==1 and self.text[prior[0][1]:].startswith("违反"):
                self.link("recipient_reference","same_noun",(pos,pos+len(term)),prior[0])
        if self.f["focus"]!="处以罚款":
            return
        matches=list(re.finditer(r"处以([0-9０-９一二三四五六七八九十百千万亿零点. ]+元以上[0-9０-９一二三四五六七八九十百千万亿零点. ]+元以下)罚款",q))
        if len(matches)!=1:
            return
        m=matches[0]
        full=self.a+m.start(),self.a+m.end()
        amount=self.a+m.start(1),self.a+m.end(1)
        self.link("focus[0]","amount",full,full,amount,parts=[(full[0],amount[0]),(amount[1],full[1])])
        for k,t in self.missing.items():
            if k.startswith("actors["):
                prefix=self.text[self.sentence:self.a]
                match=re.search(r"由("+re.escape(t)+r")责令[^。；]+；$",prefix)
                if match:
                    x=self.sentence+match.start(1)
                    self.link(k,"sanction",full,(x,x+len(t)),(self.sentence,self.a),candidate=True)

    def previous_scope(self):
        q=self.f["quote"]
        if "前款规定的范围" not in q or q.count("前款")!=1:
            return
        sources=[(a,b) for f,a,b in self.previous() if f["kind"]=="范围" and
                 self.text[b:self.a]=="\n" and re.search(r"下列[^：]+：",f["quote"])]
        if len(sources)==1:
            at=self.a+q.index("前款")
            self.link("scope","previous_scope",(at,at+2),sources[0])

    def resolve(self):
        r=self.item
        result=dict(job_id=r["job_id"],sample_id=r["sample_id"],index=r["index"],target=self.f["target"],
                    source_route=r["route"],review_status="pending",source_flags=r["flags"],fact=self.f,
                    unit_id=self.seg["unit_id"],doc_version_id=self.seg["doc_version_id"],
                    fact_id=graph.uid("fact",graph.DATASET,self.seg["unit_id"],self.seg["body_sha256"],
                                      self.seg["start"],self.seg["end"],r["index"],self.f))
        if r["route"]=="quarantine" or not r.get("support"):
            return dict(result,status="quarantine" if r["route"]=="quarantine" else "hold",links=[],
                        evidence_ids=[],support_roles={},candidate_roles={},field_support={},remaining=r["errors"])
        seg=self.seg
        span=self.f["source_span"]
        self.a,self.b=span["start"],span["end"]
        check(span==r["support"]["span"] and span["unit_id"]==seg["unit_id"]
              and span["body_sha256"]==seg["body_sha256"] and self.text[self.a:self.b]==self.f["quote"]
              and seg["start"]<=self.a<self.b<=seg["end"],"Bad primary span")
        self.lo=max(seg["start"],self.text.rfind("\n",seg["start"],self.a)+1)
        self.hi=self.text.find("\n",self.b,seg["end"])
        if self.hi<0:
            self.hi=seg["end"]
        self.sentence=max(self.lo,self.text.rfind("。",self.lo,self.a)+1)
        primary=self.span((self.a,self.b),"primary")
        fields={}
        for key,t in values(self.f):
            found=occurrences(self.text,t,self.a,self.b)
            if not found:
                self.missing[key]=t
            else:
                fields[key]=dict(mode="literal",evidence_ids=[primary],locations=found)
        check(set(self.missing)==set(r["errors"]),"Field check does not agree with source")
        self.document_chain()
        self.retention()
        self.alias()
        self.technical_scope()
        self.parallel()
        self.sanctions()
        self.previous_scope()
        for l in self.links:
            if l["field"] in self.bound and l["status"]=="linked":
                refs=[primary,l["mention_id"],l["source_id"],l["context_id"],*l["part_ids"]]
                fields[l["field"]]=dict(mode=l["rule"],evidence_ids=list(dict.fromkeys(v for v in refs if v)))
        remaining=sorted(set(self.missing)-self.bound)
        for k in remaining:
            if not any(l["field"]==k for l in self.links):
                self.links.append(dict(field=k,rule="unresolved",status="unresolved",reason=RULES["unresolved"]))
        status="hold" if remaining else "multi" if self.missing else "direct"
        candidates={role:ids for role,ids in self.roles.items() if role.startswith("candidate")}
        supports={role:ids for role,ids in self.roles.items() if role not in candidates}
        return dict(result,status=status,evidence_ids=sorted({v for ids in supports.values() for v in ids}),
                    support_roles=supports,candidate_roles=candidates,field_support=fields,
                    links=self.links,remaining=remaining)


def build(plan,rows):
    by_job={j["job_id"]:(j,s) for j,s in plan}
    check(len(by_job)==len(plan),"Duplicate jobs")
    groups=defaultdict(list)
    seen=set()
    for r in rows:
        key=(r["job_id"],r["index"])
        check(key not in seen and r["review_status"]=="pending","Duplicate or approved input")
        seen.add(key)
        groups[r["job_id"]].append(r)
    units=sorted({s["unit_id"] for j,_ in plan for s in j["targets"]})
    with closing(sqlite3.connect((pilot.DATA/graph.DATASET/"corpus.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        sources={u:db.execute("SELECT * FROM units WHERE unit_id=?",(u,)).fetchone() for u in units}
    idx=Index(sources)
    facts=[]
    for r in rows:
        job,sample=by_job[r["job_id"]]
        check(r["sample_id"]==sample,"Wrong sample")
        targets=pilot.targets(job)
        target=targets.get(r["fact"]["target"])
        if target is None:
            check(r["route"] in ("quarantine","evidence_hold") and not r.get("support"),"Unknown target")
            # Do not assign even the first target's provenance to an unknown target.
            facts.append(dict(job_id=r["job_id"],index=r["index"],sample_id=sample,status="quarantine",
                              review_status="pending",unit_id=None,doc_version_id=None,
                              fact_id=graph.uid("unassigned",job["job_id"],r["index"],r["fact"]),
                              fact=r["fact"],links=[],evidence_ids=[],support_roles={},candidate_roles={},field_support={},
                              remaining=["unknown_target"]))
        else:
            facts.append(Resolve(idx,target,r,groups[r["job_id"]]).resolve())
    return facts,idx.spans


def summary(facts,spans):
    return dict(facts=len(facts),spans=len(spans),by_status=dict(Counter(x["status"] for x in facts)),
                link_status=dict(Counter(l["status"] for f in facts for l in f["links"])),
                rules=dict(Counter(l["rule"] for f in facts for l in f["links"])),
                review_status="pending",dataset_id=graph.DATASET)


def encode(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"))


def database(path,facts,spans):
    # Each fact/evidence/role association is independently queryable. Candidate evidence
    # is not support for a missing field unless explicitly promoted by a rule.
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE evidence(evidence_id TEXT PRIMARY KEY,unit_id TEXT,body_sha256 TEXT,
                start_offset INTEGER,end_offset INTEGER,quote TEXT,source_locator TEXT);
            CREATE TABLE facts(fact_id TEXT PRIMARY KEY,sample_id TEXT,job_id TEXT,fact_index INTEGER,
                unit_id TEXT,status TEXT,review_status TEXT,record TEXT,UNIQUE(job_id,fact_index));
            CREATE TABLE supports(fact_id TEXT REFERENCES facts,evidence_id TEXT REFERENCES evidence,
                role TEXT,PRIMARY KEY(fact_id,evidence_id,role));
            CREATE TABLE candidates(fact_id TEXT REFERENCES facts,evidence_id TEXT REFERENCES evidence,
                role TEXT,PRIMARY KEY(fact_id,evidence_id,role));
            CREATE TABLE links(fact_id TEXT REFERENCES facts,ordinal INTEGER,field TEXT,rule TEXT,status TEXT,
                mention_id TEXT REFERENCES evidence,source_id TEXT REFERENCES evidence,
                context_id TEXT REFERENCES evidence,detail TEXT,PRIMARY KEY(fact_id,ordinal));
        """)
        with db:
            for key in sorted(spans):
                s=spans[key]
                db.execute("INSERT INTO evidence VALUES(?,?,?,?,?,?,?)",
                           (key,s["unit_id"],s["body_sha256"],s["start_offset"],s["end_offset"],s["quote"],encode(s["source_locator"])))
            for f in facts:
                k=f["fact_id"]
                db.execute("INSERT INTO facts VALUES(?,?,?,?,?,?,?,?)",(k,f["sample_id"],f["job_id"],f["index"],
                           f["unit_id"],f["status"],f["review_status"],encode(f)))
                for table,roles in (("supports",f["support_roles"]),("candidates",f["candidate_roles"])):
                    for role,ids in roles.items():
                        for ev in ids:
                            check(spans[ev]["unit_id"]==f["unit_id"],"Cross-unit support")
                            db.execute(f"INSERT INTO {table} VALUES(?,?,?)",(k,ev,role))
                for i,l in enumerate(f["links"]):
                    db.execute("INSERT INTO links VALUES(?,?,?,?,?,?,?,?,?)",(k,i,l["field"],l["rule"],
                               l["status"],l.get("mention_id"),l.get("source_id"),l.get("context_id"),encode(l)))
        check(not db.execute("PRAGMA foreign_key_check").fetchall(),"Dangling evidence")


def worksheet(facts,spans):
    lines=["# 多证据核对单","","先展示单段证据不足或被隔离的事实，再列出其他有指代线索的原句。所有关联均待核。",
           "区间从条文正文首字符算起，右端不含。分行引用的文字各自保留原始坐标。","",
           "[逐项数据](./事实证据关联.jsonl)　[原文片段](./证据片段.jsonl)　[统计](./关联统计.json)",""]
    def show(key):
        s=spans[key]
        return f'[{s["start_offset"]}, {s["end_offset"]})　'+s["quote"].replace("\n","<br>")
    for f in sorted(facts,key=lambda f:(f["status"]=="direct",f["sample_id"],f["job_id"],f["index"])):
        if not f["links"] and f["status"]=="direct":
            continue
        lines.extend([f'## {f["sample_id"]} · {f["job_id"]} · {f["index"]}　{f["fact"]["focus"]}　{STATUS[f["status"]]}',""])
        if "primary" not in f["support_roles"]:
            lines.extend(["无有效目标引文，不绑定任何证据。",""])
            continue
        lines.extend(["> "+show(f["support_roles"]["primary"][0]),""])
        for l in f["links"]:
            tag={"linked":"规则关联","candidate":"仅供核对","unresolved":"未确定"}[l["status"]]
            label=LABELS.get(l["field"].split("[")[0],"指代")
            lines.append(f'- **{label} · {tag}**　{l["reason"]}')
            if "source_id" in l:
                lines.append("  - 指代或动作　"+show(l["mention_id"]))
                lines.append("  - 对应文字　"+show(l["source_id"]))
                for part in l["part_ids"]:
                    lines.append("  - 动作片段　"+show(part))
                if l["context_id"]:
                    lines.append("  - 相关上下文　"+show(l["context_id"]))
        lines.append("")
    return "\n".join(lines)


def save(plan,rows,destination=OUT):
    facts,spans=build(plan,rows)
    report=summary(facts,spans)
    destination.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        root=Path(tmp)
        database(root/"多证据关联.sqlite3",facts,spans)
        for name,items in [("事实证据关联",facts),("证据片段",[spans[k] for k in sorted(spans)])]:
            (root/(name+".jsonl")).write_bytes("".join(encode(x)+"\n" for x in items).encode())
        (root/"关联统计.json").write_bytes((json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True)+"\n").encode())
        (root/"多证据核对单.md").write_bytes(worksheet(facts,spans).encode())
        for file in root.iterdir():
            file.replace(destination/file.name)
    return report


if __name__=="__main__":
    import caac_batch as batch
    import caac_batch_audit as audit
    import caac_fact_guard as guard
    audit.audit()
    plan=batch.load_plan()
    rows,_,_=guard.build(plan,audit.read("任务记录.json"))
    print(save(plan,rows))
