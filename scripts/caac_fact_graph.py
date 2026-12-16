"""Offline conversion of verified extraction candidates into a pending graph.

Never contacts an LLM or writes to the source database or a graph server.
"""
import argparse
import json
import hashlib
import re
import sqlite3
import unicodedata
from collections import Counter
from contextlib import closing
from pathlib import Path

from caac_prompt_pilot import DATA, KG, PLAN, Fact, Facts, audit_final

INPUT = DATA / "prompt-pilot-v1"
OUT = DATA / "graph-pilot-v1"
SCHEMA = KG / "07-业务事实输出.schema.json"
DATASET = "articles-v1-2026-12-15"
RELEASE = "candidate-v1"
TYPES = json.loads((KG/"02-关系类型表-v0.2.json").read_bytes())
RULES = {r["code"]:r for r in TYPES["relations"]}
FIELDS = json.loads((KG/"03-属性字典草案.json").read_bytes())
CASES = ("D21-v0.2.checked.json", "D32.checked.json")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def uid(kind, *parts):
    data = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",",":"))
    return kind + "-" + digest(data.encode())[:24]


def dump(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def schema_bytes():
    obj = Facts.model_json_schema()
    obj.update({"$schema":"https://json-schema.org/draft/2020-12/schema",
                "description":"仅描述模型的最终业务事实输出。正式 ID、偏移和证据由程序产生。"})
    return dump(obj)


def fields(value, spec):
    required = spec["required"]
    allowed = {**required, **spec["optional"]}
    check(isinstance(value,dict), "Expected an attribute object")
    check(required.keys() <= value.keys() <= allowed.keys(),
          f"Missing or extra fields: {(required.keys()-value.keys()) | (value.keys()-allowed.keys())}")
    for key, item in value.items():
        validate(item, allowed[key])


def validate(item, t):
    if t.endswith("[]") and "|" not in t:
        check(isinstance(item,list), t)
        for val in item:
            validate(val, t[:-2])
    elif t in FIELDS["structures"]:
        fields(item, FIELDS["structures"][t])
    elif t in FIELDS["enums"]:
        check(item in FIELDS["enums"][t], t)
    elif t == "object":
        check(isinstance(item,dict), t)
    elif t == "string":
        check(isinstance(item,str) and item.strip(), t)
    elif t == "integer":
        check(type(item) is int, t)
    elif t == "number":
        check(type(item) in (float,int), t)
    else:
        raise ValueError(f"Unsupported field type: {t}")


def normalize_time(times, conditions):
    if len(times)!=1:
        return None
    raw=times[0]
    s=unicodedata.normalize("NFKC",raw).replace(" ","")
    result={"source_text":raw,"purpose":"deadline","kind":"unspecified"}
    fixed={"及时":"timely","立即":"immediate","按协议":"agreement"}
    if s in fixed:
        result["kind"]=fixed[s]
        return result
    m=re.fullmatch(r"(?:(.+?)(前|后))?(\d+)(?:个)?(工作日|日|天|小时|年|月)(内)?",s)
    if m:
        anchor,direction,n,unit,within=m.groups()
        units={"工作日":"workday","日":"day","天":"day","小时":"hour","年":"year","月":"month"}
        result.update(kind="elapsed",value=int(n),unit=units[unit])
        if not anchor and len(conditions)==1 and conditions[0].endswith("后"):
            anchor,direction=conditions[0][:-1],"后"
        if anchor:
            result.update(anchor=anchor,direction=("within_" if within else "")+("after" if direction=="后" else "before"))
    return result


def condition_parts(text):
    # Split just an unambiguous simple disjunction. Never flatten nested logic.
    if text.count("或者")==1 and not re.search(r"并且|且|同时|[（）()，；]",text):
        pair=text.split("或者")
        if all(pair):
            return pair
    return [text]


def rule_attributes(f, channels):
    q=f.quote
    modal=re.search("不得|禁止|应当|必须|可以",q)
    word=modal[0] if modal else None
    kind,modality={"不得":("prohibition","must_not"),"禁止":("prohibition","must_not"),
                   "可以":("permission","may"),"应当":("obligation","must"),
                   "必须":("obligation","must")}.get(word,("obligation","stated"))
    a=dict(kind=kind,action_text=f.focus,modality=modality)
    if word:
        a["modal_text"]=word
    if f.actors:
        a["responsibility_mode"]="single" if len(f.actors)==1 else (
            "separate" if "分别" in q else "joint" if "共同" in q else "unknown")
    if len(channels)==1:
        a["channel"]=channels[0]
    timing=normalize_time(f.times,f.conditions)
    if timing:
        a["timing"]=timing
    return a


def check_fact(item, row, segment):
    payload=dict(item)
    span=payload.pop("source_span")
    f=Fact.model_validate(payload)
    check(segment["unit_id"]==span["unit_id"]==row["unit_id"],"Target mismatch")
    check(span["body_sha256"]==segment["body_sha256"]==row["body_sha256"],"Hash mismatch")
    a,b=span["start"],span["end"]
    check(segment["start"]<=a<b<=segment["end"] and row["body_text"][a:b]==f.quote,"Bad evidence span")
    check(segment["text"].count(f.quote)==1 and f.focus in f.quote and f.focus.strip(),"Bad anchor")
    for name in ("actors","recipients","conditions","exceptions","materials","times","qualifiers"):
        check(all(s.strip() and s in f.quote for s in getattr(f,name)),f"Unsupported {name}")
    return f,span


class Graph:
    def __init__(self):
        self.nodes,self.edges,self.evidence={},{},{}
        self.mapping,self.unmapped=[],[]

    def node(self,kind,identity,attrs,ev):
        key=uid(kind,identity)
        record=self.nodes.setdefault(key,dict(node_id=key,release_id=RELEASE,node_type=kind,
            attributes=attrs,evidence_ids=[],review_status="pending"))
        check(record["attributes"]==attrs, "Conflicting node identity")
        if ev not in record["evidence_ids"]:
            record["evidence_ids"].append(ev)
        return key

    def link(self,relation,start,end,ev,**attrs):
        rule=RULES[relation]
        check(self.nodes[start]["node_type"]==rule["from"] and
              self.nodes[end]["node_type"] in rule["to"],"Endpoint type")
        key=uid("edge",relation,start,end,attrs)
        record=self.edges.setdefault(key,dict(assertion_id=key,release_id=RELEASE,relation_type=relation,
            from_node_id=start,to_node_id=end,attributes=attrs,evidence_ids=[],review_status="pending",
            origin="structural" if rule["origin"]=="structural" else "extracted"))
        if ev not in record["evidence_ids"]:
            record["evidence_ids"].append(ev)
        return key

    def provenance(self,row,span):
        u=row["unit_id"]
        version=row["doc_version_id"]
        loc=dict(source_url=row["url"],file_sha256=row["file_sha256"],path=row["path"])
        if row["page_start"]:
            loc.update(page_start=row["page_start"],page_end=row["page_end"])
        a,b=span["start"],span["end"]
        ev=uid("span",DATASET,u,row["body_sha256"],a,b)
        self.evidence[ev]=dict(evidence_id=ev,dataset_id=DATASET,unit_id=u,body_sha256=row["body_sha256"],
            start_offset=a,end_offset=b,quote=row["body_text"][a:b],source_locator=loc)
        section={"FLFG":"法律法规","GFXWJ":"规范性文件","MHGZ":"民航规章","BZGF":"标准规范"}
        doc=self.node("Document",row["source_id"],dict(title=row["title"],document_type=section[row["section"]]),ev)
        src=dict(source_url=row["url"],file_sha256=row["file_sha256"],path=row["path"],artifact_id=version)
        v=self.node("DocumentVersion",version,dict(version_key=version,sources=[src],
                    validity_note="按采集载体临时分组，公布版本及适用日期待核"),ev)
        c=self.node("ClauseVersion",[DATASET,u],dict(dataset_id=DATASET,unit_id=u,article_no=row["label"],
                    body_text=row["body_text"],body_sha256=row["body_sha256"],source_locator=loc,
                    heading_path=json.loads(row["heading_path"])),ev)
        self.link("HAS_VERSION",doc,v,ev)
        self.link("CONTAINS",v,c,ev)
        return ev,c

    def convert(self,f,span,row,trace):
        ev,c=self.provenance(row,span)
        notes=[]
        if f.uncertain:
            notes.append(f.uncertain)
        if f.kind!="要求":
            self.unmapped.append(dict(trace=trace,evidence_id=ev,reason="该类事实尚未启用转换规则",fact=f.model_dump()))
            return
        v=row["doc_version_id"]
        channels=[s for s in f.qualifiers if s.endswith("信息系统")]
        if any(s.endswith("信息系统") for s in f.recipients):
            raise ValueError("Channel cannot be an Actor")
        attrs=rule_attributes(f,channels)
        if "modal_text" not in attrs:
            notes.append("未在本片段定位明确规范词，要求类别待核")
        if not f.actors:
            notes.append("不生成责任主体边")
        if len(f.times)>1 or len(channels)>1:
            notes.append("多组期限或渠道需复核")
        r=self.node("Requirement",[c,ev,f.focus],attrs,ev)
        edges=[self.link("STATES",c,r,ev)]
        for relation,values in [("RESPONSIBLE",f.actors),("NOTIFIES",f.recipients)]:
            for name in values:
                actor=self.node("Actor",[v,name],dict(name=name,actor_type="原文主体",scope=v),ev)
                extra={} if relation=="RESPONSIBLE" else {"recipient_role":"unknown"}
                edges.append(self.link(relation,r,actor,ev,source_term=name,**extra))

        # Recover the "依据《…》内容" form from the literal, not as a trigger condition.
        materials=[]
        for term in f.materials:
            received=any(s.startswith("收到") and term in s and s.endswith("后") for s in f.conditions)
            materials.append((term,"收到" if received else f.focus))
        conditions=[]
        for s in f.conditions:
            basis=re.fullmatch(r"依据(《[^》]+》)内容",s)
            if basis:
                materials.append((basis[1],"依据"))
            elif any(t in s for t in f.times) and re.fullmatch("按照.*时限要求",s):
                continue
            else:
                conditions.append(s)
        for term,usage in materials:
            match=re.fullmatch(r"(签字的|盖章的)?(《[^》]+》)",term)
            name=match[2] if match else term
            kind="Form" if name.endswith("表》") else "材料"
            material=self.node("Material",[v,name],dict(name=name,material_type=kind,scope=v),ev)
            extra={"qualifier":match[1][:-1]} if match and match[1] else {}
            if usage=="填写" and "逐项完整填写" in f.quote:
                extra["qualifier"]="逐项完整"
            edges.append(self.link("USES_MATERIAL",r,material,ev,usage=usage,source_term=term,**extra))
        for rel,values in [("REQUIRES_CONDITION",conditions),("EXCEPT_WHEN",f.exceptions)]:
            if len(values)>1:
                notes.append("多条件跨短语逻辑未确定，保留原事实待核")
                continue
            for raw in values:
                parts=condition_parts(raw)
                if len(parts)==1 and "或者" in raw:
                    notes.append("复杂组合保留整句，暂不分解")
                for part in parts:
                    k=self.node("Condition",[v,part],dict(description=part),ev)
                    edges.append(self.link(rel,r,k,ev,logic_path=["any:1"] if len(parts)>1 else ["all:1"]))
        self.mapping.append(dict(trace=trace,requirement_id=r,assertion_ids=sorted(set(edges)),
                                 evidence_id=ev,notes=notes,original=f.model_dump()))

    def export(self):
        for n in self.nodes.values():
            fields(n,FIELDS["common"]["node"])
            fields(n["attributes"],FIELDS["node_attributes"][n["node_type"]])
        for e in self.edges.values():
            fields(e,FIELDS["common"]["edge"])
            fields(e["attributes"],FIELDS["edge_attributes"][e["relation_type"]])
        for s in self.evidence.values():
            fields(s,FIELDS["structures"]["EvidenceSpan"])
        for item in [*self.nodes.values(),*self.edges.values()]:
            check(item["evidence_ids"] and set(item["evidence_ids"])<=self.evidence.keys(),"Orphan evidence")
            item["evidence_ids"].sort()
        return dict(release_id=RELEASE,review_status="pending",
                    nodes=[self.nodes[k] for k in sorted(self.nodes)],
                    edges=[self.edges[k] for k in sorted(self.edges)],
                    evidence=[self.evidence[k] for k in sorted(self.evidence)])


def build(files):
    graph=Graph()
    jobs={j["job_id"]:j for j in map(json.loads,PLAN.read_text(encoding="utf8").splitlines())}
    checked=set()
    with closing(sqlite3.connect((DATA/DATASET/"corpus.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        for path in files:
            body=path.read_bytes()
            rec=json.loads(body)
            raw=path.with_name(path.name.removesuffix(".checked.json")+".json").read_bytes()
            check(digest(raw)==rec["input_sha256"],"Wrong response")
            parent=json.loads(raw)
            check(all(rec[k]==parent[k] for k in ("sample_id","job_id","prompt_sha256")),"Response mismatch")
            check(rec["review_status"]=="pending" and rec["job_id"] not in checked,"Duplicate job or wrong status")
            checked.add(rec["job_id"])
            job=jobs[rec["job_id"]]
            replay=audit_final(job,parent)
            check(all(rec.get(k)==v for k,v in replay.items()),"Checked facts do not match source audit")
            check(rec["items"],"No facts to convert")
            segments={f"T{i}":t for i,t in enumerate(job["targets"],1)}
            for index,item in enumerate(rec["items"]):
                segment=segments[item["target"]]
                row=db.execute("SELECT * FROM units WHERE unit_id=?",(segment["unit_id"],)).fetchone()
                check(row is not None and digest(row["body_text"].encode())==row["body_sha256"],"Body hash")
                check(row["body_text"][segment["start"]:segment["end"]]==segment["text"],"Segment mismatch")
                check(digest((DATA/"2026-12-15"/row["path"]).read_bytes())==row["file_sha256"],"File hash")
                f,span=check_fact(item,row,segment)
                trace=dict(input_file=path.name,checked_sha256=digest(body),index=index,
                           sample_id=rec["sample_id"],job_id=rec["job_id"],source_status=rec["status"],
                           source_flags=row["flags"],source_issues=rec["issues"],prompt_sha256=rec["prompt_sha256"])
                graph.convert(f,span,row,trace)
    data=graph.export()
    report=dict(status="pending",facts=len(graph.mapping)+len(graph.unmapped),
                mapped=len(graph.mapping),nodes=len(graph.nodes),edges=len(graph.edges),
                spans=len(graph.evidence),node_types=dict(Counter(x["node_type"] for x in data["nodes"])),
                edge_types=dict(Counter(x["relation_type"] for x in data["edges"])),
                graph_sha256=digest(dump(data)),lineage=graph.mapping,unmapped=graph.unmapped)
    return data, report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", action="store_true",help="Export the model response schema")
    args=parser.parse_args()
    if args.schema:
        SCHEMA.write_bytes(schema_bytes())
    graph,report=build([INPUT/f for f in CASES])
    OUT.mkdir(exist_ok=True)
    (OUT/"候选子图.json").write_bytes(dump(graph))
    (OUT/"事实映射与校验.json").write_bytes(dump(report))
    print({k:v for k,v in report.items() if k not in ("lineage","unmapped")})


if __name__=="__main__":
    main()
