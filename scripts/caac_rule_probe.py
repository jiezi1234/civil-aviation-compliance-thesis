"""Round-trip candidate-only semantic paths in a rollback-only Neo4j transaction."""
from collections import Counter,defaultdict
from contextlib import closing
from uuid import uuid4

import caac_rule_graph as graph
from caac_rule_graph import gate,sg,ensure,pack,logic,fingerprint

RESULT=graph.ROOT/"事务核验.json"
ALLOWED={"HAS_CANDIDATE","MEMBER","SUBGROUP","HAS_GROUP","HAS_LOCAL_EXCEPTION","HAS_RULE_EXCEPTION",
         "EXCLUDES_TARGET","WHEN","UNAFFECTED_PEER","HAS_MEASURE","CONTAINS_ACTION","MEASURES",
         "HAS_COUNTERPARTY","RESPONSIBILITY_SCOPE"}
REMAINS="MATCH (n:CAAC37Tmp {run:$run}) RETURN count(n)"
WALK="""MATCH p=(s:CAAC37Tmp {run:$run,typ:'clause'})-[:HAS_CANDIDATE]->(a:CAAC37Tmp {run:$run})
                -[*1..5]->(v:CAAC37Tmp {run:$run})
WHERE all(n IN nodes(p) WHERE n.run=$run) AND all(e IN relationships(p) WHERE e.run=$run)
RETURN s.key AS unit, a.key AS rule, [n IN nodes(p) | n.key] AS path,
       [e IN relationships(p) | type(e)] AS rel, [e IN relationships(p) | e.ord] AS indices,
       [e IN relationships(p) | e.sha] AS proofs, v.typ AS typ, v.literal AS literal,
       v.axis AS axis, v.ops AS ops, v.vals AS vals, v.units AS units
"""


def nodes_for(data):
    result={}
    def node(k,typ,span=None,axis="",ops=None,limits=None):
        x=dict(key=k,typ=typ,literal=span[2] if span else "",axis=axis,ops=ops or [],
               vals=[b["value"] for b in limits or []],units=[b["unit"] for b in limits or []])
        ensure(result.setdefault(k,x)==x,"inconsistent_semantic_node")
    for uid in data["audit"]:
        node(uid,"clause")
    for k,r in data["rules"].items():
        node(k,"action",r["event"]["focus"])
        for x in r["complements"]:
            node(x["id"],"complement",x["span"],x["role"])
    def walk(key,t):
        for i,elem in enumerate(t["args"]):
            if elem["op"]=="atom":
                node(elem["key"],"literal",elem["span"],elem["axis"])
            else:
                child=logic.ident("subtree",key,i,elem)
                node(child,"subgroup",ops=[elem["op"]])
                walk(child,elem)
    for k,g in data["groups"].items():
        node(k,"group",axis=g["axis"],ops=[g["expr"]["op"]])
        walk(k,g["expr"])
    for k,e in data["exceptions"].items():
        node(k,"exception",e["scope"],e["axis"])
        for x in ("exception","target","peer"):
            if x in e:
                node(e[x]["key"],"literal",e[x]["span"],e[x]["axis"])
    for k,q in data["quantities"].items():
        target=q["target"]
        if target["kind"] in ("metric","embedded_action"):
            node(target["key"],target["kind"],target["span"])
        node(k,"quantity",q["span"],q["kind"],[b["op"] for b in q["limits"]],q["limits"])
    ensure(set(result)=={key for e in data["edges"] for key in (e["src"],e["dst"])},"orphan_node")
    return result


def expected(data):
    nodes=nodes_for(data)
    tail=defaultdict(list)
    for e in data["edges"]:
        ensure(e["rel"] in ALLOWED,"invalid_edge_type")
        tail[e["src"]].append(e)
    def paths(uid,path,rels,indices,proofs):
        ensure(len(path)<=7 and len(set(path))==len(path),"oversized_or_cyclic_path")
        if len(rels)>=2:
            end=nodes[path[-1]]
            yield dict(unit=uid,rule=path[1],path=path,rel=rels,indices=indices,proofs=proofs,
                       **{k:v for k,v in end.items() if k!="key"})
        for e in tail[path[-1]]:
            yield from paths(uid,path+[e["dst"]],rels+[e["rel"]],indices+[e["index"]],
                             proofs+[fingerprint(e["evidence"])])
    return sorted([p for uid in data["audit"] for p in paths(uid,[uid],[],[],[])],key=pack)


def metrics(data,actual):
    ensure(expected(data)==sorted(actual,key=pack),"changed_path_or_missing_member")
    return dict(graph_sha=fingerprint(data),nodes=len(nodes_for(data)),edges=len(data["edges"]),
                units=len(data["audit"]),actions=len(data["rules"]),walks=len(actual),
                endpoints=dict(Counter(x["typ"] for x in actual)),
                relation_counts=dict(Counter(e["rel"] for e in data["edges"])),
                paths=sorted(actual,key=pack))


def probe(tx,run,data):
    nodes=list(nodes_for(data).values())
    n=tx.run("""UNWIND $nodes AS x CREATE (v:CAAC37Tmp) SET v=x, v.run=$run RETURN count(v)""",
             run=run,nodes=nodes).single()[0]
    ensure(n==len(nodes),"missing_nodes")
    edges=defaultdict(list)
    for e in data["edges"]:
        ensure(e["rel"] in ALLOWED,"invalid_type")
        edges[e["rel"]].append(dict(src=e["src"],dst=e["dst"],ord=e["index"],sha=fingerprint(e["evidence"])))
    for rel,items in sorted(edges.items()):
        query="""UNWIND $rows AS row
          MATCH (s:CAAC37Tmp {run:$run,key:row.src}), (v:CAAC37Tmp {run:$run,key:row.dst})
          CREATE (s)-[e:%s {ord:row.ord,sha:row.sha,run:$run}]->(v) RETURN count(e)""" % rel
        ensure(tx.run(query,rows=items,run=run).single()[0]==len(items),"incomplete_join")
    actual=tx.run("""MATCH (a:CAAC37Tmp {run:$run})-[r {run:$run}]->(b:CAAC37Tmp {run:$run})
                  RETURN a.key AS src,b.key AS dst,type(r) AS rel,r.ord AS ord,r.sha AS sha""",run=run).data()
    ensure(Counter(map(pack,actual))==Counter(pack(dict(e,rel=rel)) for rel,rows in edges.items() for e in rows),
           "edge_mismatch")
    return metrics(data,tx.run(WALK,run=run).data())


def main():
    from dotenv import dotenv_values
    from neo4j import GraphDatabase
    config=dotenv_values(sg.ROOT/".env")
    with closing(sg.readonly()) as db:
        data=graph.validate(graph.read(graph.GRAPH),gate.load(db))
    run=uuid4().hex
    with GraphDatabase.driver(config["NEO4J_URI"],auth=(config["NEO4J_USERNAME"],config["NEO4J_PASSWORD"]),
                              connection_timeout=6,max_transaction_retry_time=3) as driver, \
            driver.session(database=config["NEO4J_DATABASE"]) as s:
        ensure(s.run(REMAINS,run=run).single()[0]==0,"collision")
        try:
            with s.begin_transaction(timeout=90) as tx:
                try:
                    r=probe(tx,run,data)
                finally:
                    tx.rollback()
        finally:
            n=s.run(REMAINS,run=run).single()[0]
            ensure(n==0,"rollback_failure")
    r.update(rolled_back=True,remaining_nodes=n)
    sg.save(RESULT,r)
    print(pack({k:v for k,v in r.items() if k!="paths"}))


if __name__=="__main__":
    main()
