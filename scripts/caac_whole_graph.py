"""Candidate paths including contextual evidence, scoped exceptions, and independent objections."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from uuid import uuid4

import caac_whole_archive as arch
from caac_whole_archive import ctx, sg, ensure, ROOT

GRAPH = ROOT / "规则证据图.json"
PROOF = ROOT / "图事务核验.json"
ARCHIVE_SHA = "6d8980f33356aed9e89ed965a00c32607519fd069853703e788feb9c2abcc44d"
ROLE = {"actors":"PROPOSED_ACTOR","conditions":"WHEN","times":"TIME",
        "recipients":"RECIPIENT","materials":"DOCUMENT","exceptions":"EXCEPTION_TEXT"}
KINDS = set(ROLE.values()) | {
    "PROPOSES", "GROUNDED_IN", "HAS_CANDIDATE", "HAS_GROUP", "ORIGINAL_MEMBER", "ABSTAINED",
    "CITES", "PREVIOUS", "DEFINITION", "NEARBY_ONLY", "UNKNOWN_SCOPE", "TRIGGER", "IN_CONTEXT",
    "AUXILIARY_EVIDENCE", "ANAPHOR", "POSSIBLE_ANTECEDENT", "QUALIFIED_BY", "EXCEPTS",
    "APPLIES_ONLY_TO", "UNAFFECTED", "OUTER_WHEN", "CONDITIONAL_PARENT", "AMOUNT", "TOPIC",
    "CUE", "ALTERNATIVE", "NESTED_UNDER", "MEASURE_TEXT", "ROLE_AUDIT", "MATERIAL_OPTION",
    "MEMBER_OF_LIST", "LIMITS", "CLASSIFICATION", "CATEGORY", "EXAMPLE", "NOT_AN_ACT",
    "CONTEXTUAL_ROLE", "OBJECT_CHOICE", "CONDITION_GROUP", "MEMBER", "OPERATOR", "RULE_READ",
    "FIELD_READ", "EVIDENCE", "BASIS", "LIMITED_TO", "HAS_TIMEFRAME", "GROUP_BRANCH",
    "UNDER_SCOPE","EVIDENCE_OF_REFERENCE","ISOLATED_EVIDENCE",
}
LINKS = {"citation":"CITES", "previous_article":"PREVIOUS", "definition":"DEFINITION",
         "alias":"DEFINITION", "neighbour":"NEARBY_ONLY", "internal_or_broad":"UNKNOWN_SCOPE"}
CHECK_COUNT = "MATCH (n:CAAC40Scratch {run:$run}) RETURN count(n)"
IDENTITY = "MATCH (n:CAAC40Scratch {run:$run}) RETURN n.key AS key, n.typ AS typ,n.payload AS payload"
DIRECT = """MATCH (a:CAAC40Scratch {run:$run})-[r {run:$run}]->(b:CAAC40Scratch {run:$run})
            RETURN a.key AS src, type(r) AS rel, r.ord AS ord,r.proof AS proof,b.key AS dst"""
WALK = """MATCH p=(a:CAAC40Scratch {run:$run,typ:'clause'})-[*2..4]->(b:CAAC40Scratch {run:$run})
WHERE all(n IN nodes(p) WHERE n.run=$run) AND all(e IN relationships(p) WHERE e.run=$run)
RETURN [n IN nodes(p) | n.key] AS nodes, [r IN relationships(p) | r.proof] AS proofs"""


def digest(obj):
    return sg.digest(sg.pack(obj))


class Graph:
    def __init__(self):
        self.nodes, self.edges = {}, []

    def node(self, typ, payload):
        key = typ + "-" + digest(payload)[:32]
        row = dict(key=key, typ=typ, payload=sg.pack(payload))
        ensure(self.nodes.setdefault(key,row)==row,"Node collision")
        return key

    def attach(self, a, rel, b, ordinal=0):
        ensure(a in self.nodes and b in self.nodes and rel in KINDS and a!=b, "Invalid graph link")
        edge = dict(src=a,rel=rel,dst=b,ord=ordinal)
        edge["proof"] = digest(edge)
        self.edges.append(edge)

    def source(self, row):
        ensure(row["authority"]=="source_only" and row["review_status"]=="pending","Non-source node")
        return self.node("clause",row)

    def mention(self, ref, span):
        t=ref["span"][2]
        p=sg.span(t,*span)
        return self.node("mention",dict(unit=ref["unit_id"],version=ref["doc_version_id"],
                                        body=ref["body_sha256"],file=ref["file_sha256"],span=p))

    def add(self, sid, c):
        src = c["source"]
        root = self.source(src)
        def mentions(key, kind, spans):
            for i,p in enumerate(spans):
                if p:
                    self.attach(key,kind,self.mention(src,p),i)
        refs = {k:self.node("context_source",v) for k,v in c["context"].items()}
        for i, x in enumerate(c["links"]):
            key = self.node("reference",dict(owner=root,ordinal=i,kind=x["kind"],status=x["status"],
                                              authority=x["authority"]))
            self.attach(root,LINKS[x["kind"]],key,i)
            mentions(key,"TRIGGER",[x["trigger"]])
            if x["ref"]:
                ref = c["context"][x["ref"]]
                ensure(all(src[k]==ref[k] for k in ("doc_version_id","source_id","file_sha256")),
                       "Cross-version context")
                self.attach(key,"IN_CONTEXT",refs[x["ref"]])
                if x["evidence"]:
                    self.attach(key,"EVIDENCE_OF_REFERENCE",self.mention(ref,x["evidence"]))
        ids = {}
        readouts=defaultdict(list)
        for x in c["cards"]:
            k = self.node("action",dict(owner=root,uid=x["id"],record=x["claim_sha"], mode=x["event"]["mode"],
                         kind=x["event"]["kind"],state="draft",route=x["triage"]["route"]))
            ids[x["id"]]=k
            self.attach(root,"HAS_CANDIDATE",k)
            for aid in x["origin"]["current"]:
                readouts[aid].append(k)
        for i,g in enumerate(c["groups"]):
            item = self.node("proposal",dict(owner=root,id=g["id"],order=i,mode=g["original_mode"],op=g["op"],
                                             join=g["join"],asserted=False))
            self.attach(root,"HAS_GROUP",item,i)
            for j,a in enumerate(g["actions"]):
                key = self.node("original",dict(owner=item,index=j,logic=a["logic"],separate=a["separate"]))
                self.attach(item,"ORIGINAL_MEMBER",key,j)
                mentions(key,"GROUNDED_IN",[a["evidence"],a["body"]])
                for n,k in enumerate(readouts[a["act"]]):
                    self.attach(key,"PROPOSES",k,n)
            for j,(trigger,ref,proof) in enumerate(c["group_evidence"][g["id"]]["ref"]):
                ensure(any(x["ref"]==ref and x["authority"]=="context_only" and
                           x["trigger"][2]==trigger[2] for x in c["links"]), "Prohibited borrowed evidence")
                key=self.node("context_support",dict(proposal=item,index=j,source=ref,asserted=False))
                self.attach(item,"AUXILIARY_EVIDENCE",key,j)
                mentions(key,"TRIGGER",[trigger])
                self.attach(key,"EVIDENCE",self.mention(c["context"][ref],proof))
                self.attach(key,"IN_CONTEXT",refs[ref])
        for i,z in enumerate(c["detached"]):
            old=z["original"]
            k=self.node("separate",dict(owner=root,index=i,why=z["reason"],old=old["claim_sha"] if
                                         "claim_sha" in old else digest(old)))
            self.attach(root,"NOT_AN_ACT",k,i)
            mentions(k,"ISOLATED_EVIDENCE",[old["event"]["focus"]])
        for x in c["cards"]:
            k,e=ids[x["id"]],x["event"]
            mentions(k,"GROUNDED_IN",[e["focus"]])
            mentions(k,"CUE",[e["cue"]])
            for field,kind in ROLE.items():
                mentions(k,kind,e[field])
            mentions(k,"TOPIC",x["subjects"]["topics"])
            mentions(k,"OUTER_WHEN",x["scope"]["outer"])
            mentions(k,"OBJECT_CHOICE",x["object_options"])
            for i,aux in enumerate(x["embedded"]):
                aux_key=self.node("embedded",dict(action=k,index=i,role=aux["type"]))
                self.attach(k,"CONTEXTUAL_ROLE",aux_key,i)
                mentions(aux_key,"BASIS",[aux["mention"]])
                mentions(aux_key,"MEMBER",aux.get("parts",[]))
                mentions(aux_key,"OPERATOR",aux.get("connectors",[]))
            if x.get("parent"):
                self.attach(k,"NESTED_UNDER",ids[x["parent"]])
            if x["scope"].get("parent"):
                self.attach(k,"CONDITIONAL_PARENT",ids[x["scope"]["parent"]["id"]])
            if g := x["conditional"]:
                group=self.node("condition_group",dict(action=k,op=g["op"]))
                self.attach(k,"CONDITION_GROUP",group)
                mentions(group,"OPERATOR",[g["cue"]])
                mentions(group,"MEMBER",g["members"])
            for i,group in enumerate(x["lists"]):
                l=self.node("list",dict(action=k,index=i,kind=group["kind"],logic=group["logic"]))
                self.attach(k,"GROUP_BRANCH",l,i)
                mentions(l,"MEMBER_OF_LIST",group["members"])
                for j,limit in enumerate(group["local"]):
                    opt=self.node("optional",dict(parent=l,index=j))
                    self.attach(l,"MATERIAL_OPTION",opt,j)
                    mentions(opt,"LIMITS",[limit["target"]])
                    mentions(opt,"WHEN",[limit["test"]])
            if cl := x.get("classification"):
                l=self.node("classification",dict(action=k,logic=cl["logic"]))
                self.attach(k,"CLASSIFICATION",l)
                for i,member in enumerate(cl["members"]):
                    cat = self.node("category",dict(parent=l,index=i,head=member["label"],
                                                     exhaustive=member["exhaustive"]))
                    self.attach(l,"CATEGORY",cat,i)
                    mentions(cat,"EXAMPLE",[p["text"] for p in member["examples"]])
            for i,exc in enumerate(x["exceptions"]):
                l=self.node("exception",dict(action=k,index=i,scope=exc["type"]))
                self.attach(k,"EXCEPTS",l,i)
                mentions(l,"WHEN",[exc["exception"]])
                mentions(l,"APPLIES_ONLY_TO",[exc["target"]])
                mentions(l,"UNAFFECTED",[exc.get("untouched")])
            for i,q in enumerate(x["amounts"]):
                n=self.node("measure",dict(action=k,index=i,kind=q["kind"],scope=q["scope"],
                                           limits=q["limits"],period=q["period"],issues=q["issues"]))
                self.attach(k,"AMOUNT",n,i)
                mentions(n,"MEASURE_TEXT",[q["span"]])
            for i,p in enumerate(x["coreference"]):
                l=self.node("reference_read",dict(action=k,index=i,method=p["link"],status=p["state"]))
                self.attach(k,"ANAPHOR",l,i)
                mentions(l,"TRIGGER",[p["mention"]])
                mentions(l,"POSSIBLE_ANTECEDENT",[p["antecedent"]])
            for level,rel in (("group_votes","RULE_READ"),("act_votes","FIELD_READ")):
                for i,(origin,v) in enumerate(sorted(x["review"][level].items())):
                    l=self.node("review",dict(action=k,index=i,request=v["reply"],origin=origin,
                                              usable=v["usable"],tag=v["tag"],reason=v["reason"]))
                    self.attach(k,rel,l,i)
                    for j,q in enumerate(v["evidence"]):
                        row=src if q["source"]=="T" else c["context"][q["source"]]
                        self.attach(l,"EVIDENCE",self.mention(row,q["span"]),j)


def export(data):
    arch.gate.block_release(data)
    graph = Graph()
    for sid, case in sorted(data["cases"].items()):
        graph.add(sid,case)
    ensure(len(set(x["proof"] for x in graph.edges))==len(graph.edges),"Duplicate edges")
    return dict(nodes=sorted(graph.nodes.values(),key=lambda x:x["key"]),edges=sorted(graph.edges,key=sg.pack),
                source=digest(data), issued=0, authority="draft_only")


def expected(g):
    edges=defaultdict(list)
    for e in g["edges"]:
        edges[e["src"]].append(e)
    def walk(nodes,proofs):
        ensure(len(nodes)==len(set(nodes)),"Candidate cycle")
        if len(proofs)>=2:
            yield dict(nodes=nodes,proofs=proofs)
        if len(proofs)<4:
            for e in edges[nodes[-1]]:
                yield from walk(nodes+[e["dst"]],proofs+[e["proof"]])
    return sorted([p for x in g["nodes"] if x["typ"]=="clause" for p in walk([x["key"]],[])],key=sg.pack)


def summary(g):
    paths=expected(g)
    return dict(archive=ARCHIVE_SHA, graph=digest(g), nodes=len(g["nodes"]),edges=len(g["edges"]),
                kinds=dict(Counter(x["typ"] for x in g["nodes"])),
                relationships=dict(Counter(e["rel"] for e in g["edges"])),
                paths=len(paths), path_hash=digest(paths),published=0)


def test_transaction(tx, run, graph):
    count = tx.run("UNWIND $rows AS x CREATE (n:CAAC40Scratch) SET n=x, n.run=$run RETURN count(n)",
                   rows=graph["nodes"],run=run).single()[0]
    ensure(count==len(graph["nodes"]),"Graph node count")
    by_kind=defaultdict(list)
    for e in graph["edges"]:
        ensure(e["rel"] in KINDS,"Unregistered relationship")
        by_kind[e["rel"]].append(e)
    for rel,rows in sorted(by_kind.items()):
        query="""UNWIND $rows AS e MATCH (s:CAAC40Scratch {run:$run,key:e.src}),
                 (t:CAAC40Scratch {run:$run,key:e.dst})
                 CREATE (s)-[r:%s {ord:e.ord,proof:e.proof,run:$run}]->(t) RETURN count(r)""" % rel
        ensure(tx.run(query,rows=rows,run=run).single()[0]==len(rows),"Missing endpoint")
    nodes = tx.run(IDENTITY,run=run).data()
    ensure(sorted(nodes,key=lambda x:x["key"])==graph["nodes"],"Round trip changed a node")
    ensure(sorted(tx.run(DIRECT,run=run).data(),key=sg.pack)==graph["edges"],"Round trip changed an edge")
    ensure(sorted(tx.run(WALK,run=run).data(),key=sg.pack)==expected(graph),"Round trip changed a path")


def probe(graph):
    from dotenv import dotenv_values
    from neo4j import GraphDatabase
    cfg=dotenv_values(sg.ROOT/".env",interpolate=False)
    run=uuid4().hex
    with GraphDatabase.driver(cfg["NEO4J_URI"],auth=(cfg["NEO4J_USERNAME"],cfg["NEO4J_PASSWORD"]),
                              connection_timeout=8,max_transaction_retry_time=2) as driver, \
            driver.session(database=cfg["NEO4J_DATABASE"]) as session:
        ensure(session.run(CHECK_COUNT,run=run).single()[0]==0,"Run tag collision")
        try:
            with session.begin_transaction(timeout=150) as tx:
                try:
                    test_transaction(tx,run,graph)
                finally:
                    tx.rollback()
        finally:
            left = session.run(CHECK_COUNT,run=run).single()[0]
            ensure(left==0,"Scratch transaction left residual nodes")
    return dict(summary(graph),rollback=True,remaining=left)


def load():
    ensure(sg.file_sha(arch.OUT)==ARCHIVE_SHA, "Unsealed archive")
    return ctx.read(arch.OUT)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe",action="store_true")
    args=p.parse_args()
    g=export(load())
    if not GRAPH.exists():
        sg.save(GRAPH,g)
    ensure(g==ctx.read(GRAPH),"Stale graph")
    if args.probe:
        result=probe(g)
        ctx.freeze(PROOF,result)
    if PROOF.is_file():
        ensure(ctx.read(PROOF)==dict(summary(g),rollback=True,remaining=0),"Incorrect probe receipt")
    print({k:v for k,v in summary(g).items() if k!="relationships"}, "receipt",PROOF.exists())
