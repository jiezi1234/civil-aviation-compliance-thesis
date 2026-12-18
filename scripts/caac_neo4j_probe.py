"""Exercise real, scoped Neo4j traversals. Always roll back, including on failed assertions."""
from __future__ import annotations

from collections import defaultdict, Counter
from contextlib import closing
from uuid import uuid4

from dotenv import dotenv_values
from neo4j import GraphDatabase

import caac_evidence_gate as gate
import caac_qa_paths as paths
from caac_evidence_gate import sg, ensure, pack

OUTPUT = sg.OUT / "Neo4j事务核验.json"
INVENTORY = """
UNWIND $sources AS publication
CREATE (s:CAAC34Temp:CAAC34Source {run:$run, key:publication.key})
WITH s, publication UNWIND publication.files AS file
CREATE (s)-[:FILE_AT_SOURCE {run:$run}]->(v:CAAC34Temp:CAAC34File {key:file.key, run:$run, sha:file.sha})
WITH v, file UNWIND file.clauses AS unit
CREATE (v)-[:CONTAINS {run:$run}]->(c:CAAC34Temp:CAAC34Clause {key:unit.key, sha:unit.sha, run:$run})
RETURN count(c) AS n
"""
LOOKUP = """
MATCH (s:CAAC34Source {run:$run})-[a:FILE_AT_SOURCE {run:$run}]->(f:CAAC34File {run:$run})
      -[b:CONTAINS {run:$run}]->(c:CAAC34Clause {run:$run})
RETURN s.key AS source, f.key AS file, f.sha AS fsha, c.key AS clause, c.sha AS sha
"""
WALK = """
MATCH p=(s:CAAC34Clause:CAAC34Peer {run:$run,key:$key})
 -[:REFINES_PROCEDURE|SPECIFIES_DEADLINE*1..3]->(:CAAC34Clause:CAAC34Peer {run:$run})
WHERE length(p)<=$limit AND all(n IN nodes(p) WHERE n.run=$run)
 AND all(r IN relationships(p) WHERE r.run=$run)
RETURN [n IN nodes(p) | n.key] AS path, [r IN relationships(p) | type(r)] AS kinds,
       [r IN relationships(p) | r.proofs] AS evidence ORDER BY length(p)
"""
REMAINS = "MATCH (n:CAAC34Temp {run:$run}) RETURN count(n)"


def inputs(db, view):
    docs = defaultdict(lambda: defaultdict(list))
    hashes, baseline = {}, {}
    for row in db.execute("SELECT source_id,doc_version_id,file_sha256,unit_id,body_sha256 FROM evidence ORDER BY 4"):
        s,v,f,u,h = tuple(row)
        docs[s][v].append(dict(key=u,sha=h))
        hashes[v] = f
        baseline[u] = (s,v,f,h)
    sources = [dict(key=s,files=[dict(key=v,sha=hashes[v],clauses=items)
                                  for v,items in files.items()]) for s,files in docs.items()]
    peers, others = set(view.source), []
    for k, n in view.graph["nodes"].items():
        if n["type"] != "ClauseVersion":
            others.append(dict(key=k, typ=n["type"], timing=n.get("timing",[])))
    relations = defaultdict(list)
    for k,e in view.graph["edges"].items():
        relations[e["rel"]].append(dict(src=e["src"], dst=e["dst"], key=k, proofs=e["evidence"]))
    records, edges = paths.evidence(db)
    peers.update(r["unit_id"] for r in records.values())
    for e in edges:
        relations[e["kind"]].append(dict(src=records[e["start"]]["unit_id"], dst=records[e["end"]]["unit_id"],
                                        key=gate.fingerprint(e), proofs=[gate.fingerprint(v) for v in e["evidence"]]))
    return sources, baseline, sorted(peers), others, relations, edges


def probe(tx, run, data, view):
    sources, baseline, peers, others, relations, edges = data
    ensure(tx.run(INVENTORY,run=run,sources=sources).single()[0]==len(baseline), "Projection size")
    found = {}
    for r in tx.run(LOOKUP,run=run):
        ensure(r["clause"] not in found, "Multiple carrier paths")
        found[r["clause"]] = r["source"],r["file"],r["fsha"],r["sha"]
    ensure(found==baseline, "Changed source paths")
    n = tx.run("""MATCH (n:CAAC34Clause {run:$run}) WHERE n.key IN $peers SET n:CAAC34Peer
                  RETURN count(n)""", run=run, peers=peers).single()[0]
    ensure(n==len(peers), "Missing activation")
    tx.run("""UNWIND $nodes AS r CREATE (:CAAC34Temp:CAAC34Peer {run:$run,key:r.key,
              typ:r.typ,timing:r.timing})""",run=run,nodes=others).consume()
    allowed = {"STATES","RESPONSIBLE","ENFORCED_BY","NOTIFIES","TARGETS_PARTY","REQUIRES_CONDITION",
               "EXCEPT_WHEN","USES_MATERIAL","REFINES_PROCEDURE","SPECIFIES_DEADLINE","REFERS_TO"}
    for tag, links in sorted(relations.items()):
        ensure(tag in allowed, "Invalid relation type")
        query = """UNWIND $links AS r
            MATCH (a:CAAC34Peer {run:$run,key:r.src}), (b:CAAC34Peer {run:$run,key:r.dst})
            CREATE (a)-[e:%s {run:$run,key:r.key,proofs:r.proofs}]->(b) RETURN count(e)""" % tag
        ensure(tx.run(query, run=run, links=links).single()[0] == len(links), "Join error")
    all_edges = tx.run("""MATCH (a:CAAC34Peer {run:$run})-[e {run:$run}]->(b:CAAC34Peer {run:$run})
                      RETURN a.key AS src, b.key AS dst, e.key AS key, type(e) AS rel, e.proofs AS proofs""",
                       run=run).data()
    expect = [dict(r,rel=k) for k,rows in relations.items() for r in rows]
    ensure(Counter(map(pack,all_edges))==Counter(map(pack,expect)), "Orphan or changed evidence")
    timing = tx.run("""MATCH (:CAAC34Clause {run:$run})-[:STATES {run:$run}]->(a:CAAC34Peer {run:$run})
                     RETURN a.key AS id, a.timing AS times""",run=run).data()
    verify = {key: [v["span"] for v in card["evidence"]["times"]] for key,card in view.cards.items()}
    ensure(len(timing)==len(verify) and {v["id"]:v["times"] for v in timing}==verify, "Timing drift")
    steps = {}
    for limit in (1,2,3):
        results = tx.run(WALK,run=run,key=paths.VERSIONS["start"][0],limit=limit).data()
        ensure(len(results)==limit,"Wrong path count")
        for i,r in enumerate(results,1):
            ensure(r["path"] == [paths.VERSIONS[t][0] for t in ("start","form","deadline","channel")[:i+1]]
                   and r["kinds"]==[e["kind"] for e in edges[:i]]
                   and r["evidence"]==[[gate.fingerprint(v) for v in e["evidence"]] for e in edges[:i]],
                   "Wrong branch or evidence")
        steps[str(limit)] = results[-1]
    return dict(publications=len(sources), versions=sum(len(s["files"]) for s in sources),
                verified_source_paths=len(found), actions=len(verify), time_properties=sum(map(len,verify.values())),
                cross_clause_edges=len(edges), verified_candidate_edges=len(all_edges)-len(edges),
                counts=dict(Counter(e["rel"] for e in all_edges)), paths=steps)


def main():
    settings = dotenv_values(sg.ROOT / ".env")
    run = uuid4().hex
    with closing(sg.readonly()) as db:
        view = gate.load(db)
        data = inputs(db,view)
    with GraphDatabase.driver(settings["NEO4J_URI"],auth=(settings["NEO4J_USERNAME"],settings["NEO4J_PASSWORD"]),
                              connection_timeout=6,max_transaction_retry_time=3) as driver, \
            driver.session(database=settings["NEO4J_DATABASE"]) as session:
        ensure(session.run(REMAINS,run=run).single()[0]==0,"Probe collision")
        with session.begin_transaction(timeout=120) as tx:
            try:
                report = probe(tx,run,data,view)
            finally:
                tx.rollback()
        n = session.run(REMAINS,run=run).single()[0]
        ensure(n==0, "Probe not rolled back")
    report.update(rolled_back=True, remaining_nodes=n, source_sha=gate.SOURCE_SHA, graph_sha=gate.GRAPH_SHA)
    sg.save(OUTPUT, report)
    print(pack({k:v for k,v in report.items() if k!="paths"}))


if __name__ == "__main__":
    main()
