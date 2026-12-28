"""Load the existing CAAC source graph and the frozen G/H/N candidate subgraphs into Neo4j.

The default plan is offline. --apply inserts missing records only. --verify uses a new
connection to compare every persisted property and both ends of every relationship.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from urllib.parse import urlparse

from dotenv import dotenv_values
from neo4j import GraphDatabase, READ_ACCESS

import caac_source_graph as sg
from caac_source_graph import ensure

TAG = "caac-source-v1-subjects-v12"
INPUT = sg.DATA / "subjects-v12"
AUDIT = sg.ROOT / "docs" / "思路总结" / "开题报告" / "附件" / "02-三组子图核对.json"
SOURCE_SHA = "adfc0bebb2f5679cbd8d4c70d683549a4e5e29728b06f4bd54f83aba8d850f9a"
BUSINESS = {"Document", "DocumentVersion", "ClauseVersion", "Requirement", "Actor",
            "Material", "Condition", "RegulatedObject"}
TYPES = {"Publication", "Carrier", "Clause", "Piece", "CitationHint"} | BUSINESS
BUSINESS_RELS = {"HAS_VERSION", "CONTAINS", "STATES", "RESPONSIBLE", "NOTIFIES",
                 "REQUIRES_CONDITION", "ENFORCED_BY", "EXCEPT_WHEN", "TARGETS_PARTY",
                 "USES_MATERIAL", "REGULATES_OBJECT"}
RELATIONS = BUSINESS_RELS | {"FILE_AT_SOURCE", "HAS_PIECE", "HAS_CITATION_HINT", "SOURCE_CLAUSE"}
SIZE = 400


def packed(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def flat(obj):
    out = {}
    for k, v in obj.items():
        if v is None:
            continue
        if isinstance(v, dict) or (isinstance(v, list) and not all(isinstance(q, str) for q in v)):
            out[k + "_json"] = packed(v)
        else:
            out[k] = v
    return out


def short(text, width=16):
    t = "".join(text.split())
    return t if len(t) <= width else t[:width-1] + "…"


class Projection:
    def __init__(self):
        self.nodes = {}
        self.edges = {}
        self.evidence = set()
        self.inputs = {}

    def node(self, label, key, props):
        ensure(label in TYPES and key and key not in self.nodes, "Invalid or repeated node "+key)
        self.nodes[key] = (label, dict(flat(props), caac_key=key, caac_import=TAG))

    def edge(self, kind, src, dst, props, key=None):
        key = key or kind + "/" + dst
        ensure(src in self.nodes and dst in self.nodes, "Missing endpoint")
        ensure(kind in RELATIONS and key not in self.edges, "Invalid or repeated edge "+key)
        self.edges[key] = (kind, src, dst, dict(flat(props), caac_key=key, caac_import=TAG))

    def describe(self):
        return dict(nodes=len(self.nodes), relationships=len(self.edges),
                    node_types=dict(Counter(label for label, _ in self.nodes.values())),
                    edge_types=dict(Counter(kind for kind, *_ in self.edges.values())),
                    node_layers=dict(Counter(p["layer"] for _, p in self.nodes.values())),
                    edge_layers=dict(Counter(p["layer"] for *_, p in self.edges.values())),
                    evidence=len(self.evidence), input_hashes=self.inputs)


def sources(plan, db):
    report = sg.verify(db)
    ensure(report["logical_sha256"] == SOURCE_SHA, "Unexpected source snapshot")
    plan.inputs["source"] = SOURCE_SHA
    for row in db.execute("SELECT * FROM publication"):
        plan.node("Publication", row["source_id"], dict(row, name=row["title"], layer="source"))
    for row in db.execute("SELECT * FROM carrier"):
        key = row["doc_version_id"]
        plan.node("Carrier", key, dict(row, layer="source", name=row["path"].rsplit("/",1)[-1]))
        plan.edge("FILE_AT_SOURCE", row["source_id"], key, {"layer":"source"})
    for row in db.execute("SELECT * FROM clause"):
        key = row["unit_id"]
        ensure(sg.digest(row["body_text"]) == row["body_sha256"], "Wrong text "+key)
        plan.node("Clause", key, dict(row, name=row["label"], layer="source"))
        plan.edge("CONTAINS", row["doc_version_id"], key, {"layer":"source"})
    for row in db.execute("SELECT * FROM piece"):
        key = row["chunk_id"]
        parent = plan.nodes[row["parent_id"]][1]
        quote = parent["body_text"][row["evidence_start"]:row["evidence_end"]]
        ensure(quote and sg.digest(quote)==row["quote_sha256"], "Wrong chunk "+key)
        plan.node("Piece", key, dict(row, layer="source", quote=quote, name=short(quote)))
        plan.edge("HAS_PIECE", row["parent_id"], key, {"layer":"source"})
    # Retain unconfirmed, missing and self-reference hints without asserting a citation.
    for row in db.execute("SELECT * FROM citation_hint"):
        key = "hint/"+row["origin"]+"/"+str(row["start"])
        plan.node("CitationHint", key, dict(row, name=row["quote"], layer="source",
                                           review_status="pending", published=False))
        plan.edge("HAS_CITATION_HINT", row["origin"], key, {"layer":"source","published":False})


def business(plan, db, tag, record):
    path = INPUT / (tag+"-候选子图.json")
    notes = INPUT / (tag+"-主体与条件证据.json")
    sha = sg.file_sha(path)
    ensure(sha == record["sha256"], "Unexpected candidate file "+tag)
    plan.inputs[tag] = sha
    plan.inputs[tag+"_samples"] = sg.file_sha(notes)
    raw = json.loads(path.read_bytes())
    graph = raw["graph"]
    ensure(graph["review_status"] == "pending" and graph["release_id"] == "candidate-v1",
           "Expected candidate graph")
    samples = {}
    for fact in json.loads(notes.read_bytes())["facts"]:
        sid = fact["sample_id"]
        ensure(sid.startswith(tag) and samples.setdefault(fact["unit_id"], sid)==sid, "Ambiguous sample")
    proofs = {}
    spans = defaultdict(list)
    rows = {}
    for proof in graph["evidence"]:
        uid, eid = proof["unit_id"], proof["evidence_id"]
        if uid not in rows:
            rows[uid] = db.execute("SELECT * FROM evidence WHERE unit_id=?", (uid,)).fetchone()
        row = rows[uid]
        ensure(row and row["body_sha256"] == proof["body_sha256"] and
               row["file_sha256"] == proof["source_locator"]["file_sha256"], "Wrong source "+uid)
        sg.span(row["body_text"], proof["start_offset"], proof["end_offset"], proof["quote"])
        ensure(eid not in plan.evidence, "Repeated span")
        proofs[eid] = proof
        plan.evidence.add(eid)
        spans[uid].append(proof)

    def properties(obj):
        ensure(obj["review_status"] == "pending" and obj["release_id"]=="candidate-v1", "Status drift")
        items = [proofs[eid] for eid in obj["evidence_ids"]]
        uid, = {e["unit_id"] for e in items}
        attr = obj["attributes"]
        # Preserve all original graph fields. Neo4j properties cannot store nested dictionaries.
        p = dict(attr, layer="candidate", published=False, cohort=tag, sample_id=samples[uid],
                 unit_id=uid, quotes=[e["quote"] for e in items], attributes_json=packed(attr))
        p.update({k:v for k,v in obj.items() if k != "attributes"})
        return p

    focus = {nid:raw["actions"][aid] for aid,nid in raw["action_nodes"].items()}
    linked = set()
    for item in graph["nodes"]:
        p = properties(item)
        label, nid, uid = p["node_type"], p["node_id"], p["unit_id"]
        ensure(label in BUSINESS, "Unknown candidate label")
        row = rows[uid]
        if label == "Document":
            ensure(p["title"] == row["title"], "Document mismatch")
            p["name"] = p["title"]
        elif label == "DocumentVersion":
            ensure(p["version_key"] == row["doc_version_id"], "Carrier mismatch")
            p["name"] = p["sample_id"]+" 文件版本"
        elif label == "ClauseVersion":
            ensure(item["attributes"]["unit_id"] == uid and uid not in linked and
                   p["body_sha256"] == row["body_sha256"] and p["body_text"] == row["body_text"] and
                   p["article_no"] == row["label"], "Clause mismatch")
            p["name"] = p["sample_id"]+" · "+p["article_no"]
            p["title"] = row["title"]
            p["evidence_json"] = packed(spans[uid])
            linked.add(uid)
        elif label == "Requirement":
            action = focus[nid]
            position = action["focus"]
            sg.span(row["body_text"], position["start"], position["end"], position["text"])
            p.update(name=p["action_text"], action_id=action["action_id"],
                     focus_start=position["start"], focus_end=position["end"],
                     action_json=packed(action))
            if action.get("expression"):
                p["expression"] = action["expression"]["text"]
        elif label == "Condition":
            p["name"] = short(p["description"])
        ensure(p.get("name"), "Missing caption")
        plan.node(label, nid, p)
        if label == "ClauseVersion":
            plan.edge("SOURCE_CLAUSE", nid, uid, dict(layer="trace", sample_id=p["sample_id"],
                      unit_id=uid, body_sha256=p["body_sha256"], published=False))
    ensure(linked == set(spans), "Unbound proof span")
    for item in graph["edges"]:
        p = properties(item)
        kind, a, b = p["relation_type"], p["from_node_id"], p["to_node_id"]
        ensure(kind in BUSINESS_RELS and
               all(plan.nodes[i][1]["sample_id"]==p["sample_id"] for i in (a,b)), "Foreign endpoint")
        plan.edge(kind, a, b, p, p["assertion_id"])


def project():
    plan = Projection()
    manifest = json.loads(AUDIT.read_bytes())
    with closing(sg.readonly()) as db:
        sources(plan, db)
        for tag in "GHN":
            business(plan, db, tag, manifest[tag])
    m = plan.describe()
    ensure(m["node_layers"] == {"source":49277,"candidate":584} and m["evidence"]==1211 and
           m["edge_layers"] == {"source":48909,"candidate":676,"trace":62}, "Wrong snapshot size")
    return plan


def compare(tx, plan, complete):
    """Only accept a missing record or an exact prior copy. Never overwrite user edits."""
    seen_nodes, seen_edges = set(), set()
    for r in tx.run("MATCH (n) WHERE n.caac_import=$tag RETURN labels(n) AS labels, properties(n) AS p",
                    tag=TAG):
        p = r["p"]
        key = p["caac_key"]
        labels = r["labels"]
        ensure(key not in seen_nodes and len(labels) == 1 and
               plan.nodes.get(key) == (labels[0], p), "Node drift "+key)
        seen_nodes.add(key)
    for r in tx.run("""MATCH (a)-[e]->(b) WHERE e.caac_import=$tag
                     RETURN type(e) AS kind,a.caac_key AS src,b.caac_key AS dst,properties(e) AS p,
                         a.caac_import AS sa,b.caac_import AS sb""", tag=TAG):
        p = r["p"]
        key = p["caac_key"]
        ensure(r["sa"] == r["sb"] == TAG and key not in seen_edges and
               plan.edges.get(key) == (r["kind"], r["src"], r["dst"], p), "Edge drift "+key)
        seen_edges.add(key)
    if complete:
        ensure(len(seen_nodes)==len(plan.nodes) and len(seen_edges)==len(plan.edges), "Missing graph rows")
    return seen_nodes, seen_edges


def write_group(session, query, rows, node):
    total = 0
    for start in range(0, len(rows), SIZE):
        batch = rows[start:start+SIZE]
        with session.begin_transaction() as tx:
            result = tx.run(query, rows=batch, tag=TAG)
            count = result.single(strict=True)["n"]
            stats = result.consume().counters
            created = stats.nodes_created if node else stats.relationships_created
            ensure(count == created == len(batch), "Incomplete batch or concurrent write")
            tx.commit()
            total += count
    return total


def apply(session, plan):
    with session.begin_transaction() as tx:
        seen_nodes, seen_edges = compare(tx, plan, False)
        # Do not adopt a different graph or collide with someone else's keys.
        outsiders = tx.run("""MATCH (n) WHERE n.caac_import IS NULL OR n.caac_import <> $tag
                              RETURN count(n) AS n""", tag=TAG).single()["n"]
        ensure(not outsiders, "Unexpected nodes outside the scoped database import")
    by_type, by_path = defaultdict(list), defaultdict(list)
    for key,(label,p) in plan.nodes.items():
        if key not in seen_nodes:
            by_type[label].append(p)
    for key,(kind,a,b,p) in plan.edges.items():
        if key not in seen_edges:
            by_path[plan.nodes[a][0],kind,plan.nodes[b][0]].append(dict(a=a,b=b,p=p))
    for label in sorted(TYPES):
        session.run(f"""CREATE CONSTRAINT caac54_{label} IF NOT EXISTS
                        FOR (n:{label}) REQUIRE n.caac_key IS UNIQUE""").consume()
    session.run("CALL db.awaitIndexes(90)").consume()
    created = Counter(nodes=0,relationships=0)
    for label, batch in by_type.items():
        query = f"UNWIND $rows AS p CREATE (n:{label}) SET n=p RETURN count(n) AS n"
        created["nodes"] += write_group(session, query, batch, True)
        print("Nodes",label,len(batch),flush=True)
    for (left,kind,right), batch in by_path.items():
        query = f"""UNWIND $rows AS row
           MATCH (a:{left} {{caac_key: row.a, caac_import: $tag}})
           MATCH (b:{right} {{caac_key: row.b, caac_import: $tag}})
           CREATE (a)-[e:{kind}]->(b) SET e=row.p RETURN count(e) AS n"""
        created["relationships"] += write_group(session, query, batch, False)
        print("Edges",left,kind,right,len(batch),flush=True)
    print("Inserted",dict(created),flush=True)
    return dict(created)


def connect(settings, *, timeout=None):
    uri = settings["NEO4J_URI"]
    ensure(urlparse(uri).hostname in ("localhost","127.0.0.1","::1") and
           settings["NEO4J_DATABASE"]=="neo4j", "Use project-local Neo4j only")
    limits = ({"connection_timeout":8} if timeout is None else
              {"connection_timeout":min(timeout,8),"connection_acquisition_timeout":timeout})
    return GraphDatabase.driver(uri,auth=(settings["NEO4J_USERNAME"],settings["NEO4J_PASSWORD"]),
                                max_transaction_retry_time=0,**limits)


def readback(settings, plan):
    with connect(settings) as driver, driver.session(database="neo4j",default_access_mode=READ_ACCESS,
                                                    fetch_size=500) as session:
        with session.begin_transaction() as tx:
            compare(tx,plan,True)
            checks = {}
            for name, q, expected in [
                ("all_source_paths", """MATCH (:Publication)-[:FILE_AT_SOURCE]->(:Carrier)
                   -[:CONTAINS]->(c:Clause)-[:HAS_PIECE]->(p:Piece)
                   WHERE p.caac_import=$tag AND p.parent_id=c.unit_id
                   RETURN count(p) AS n""",28982),
                ("candidate_traces", """MATCH (c:Clause)<-[:SOURCE_CLAUSE]-(v:ClauseVersion)
                   -[:STATES]->(r:Requirement)
                   WHERE r.caac_import=$tag AND v.unit_id=c.unit_id AND c.body_sha256=v.body_sha256
                   AND r.review_status='pending' AND r.published=false RETURN count(r) AS n""",174),
                ("exercise", """MATCH (c:ClauseVersion {sample_id:'N15'})-[:STATES]->(r:Requirement)
                    -[:RESPONSIBLE]->(a:Actor) WHERE c.caac_import=$tag RETURN count(r) AS n""",5),
                ("published", """MATCH (n) WHERE n.caac_import=$tag AND n.published=true
                    RETURN count(n) AS n""",0),
            ]:
                checks[name] = tx.run(q,tag=TAG).single(strict=True)["n"]
                ensure(checks[name]==expected, "Readback failed "+name)
            tx.commit()
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--verify", action="store_true")
    parser.add_argument("--receipt", action="store_true", help="Print machine-readable summary")
    args = parser.parse_args()
    plan = project()
    stats = plan.describe()
    print("Validated",stats["nodes"],"nodes",stats["relationships"],"relationships",flush=True)
    if args.apply or args.verify:
        settings = dotenv_values(sg.ROOT / ".env")
        if args.apply:
            # Serialize project imports on the server. Committed batches survive a disconnect.
            import fcntl
            with (sg.ROOT/".dev"/"caac-neo4j-import.lock").open("a") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                with connect(settings) as driver, driver.session(database="neo4j") as session:
                    stats["inserted"] = apply(session, plan)
        stats["checks"] = readback(settings,plan)
        print("All properties and endpoints verified",stats["checks"],flush=True)
    if args.receipt:
        print(packed(stats))


if __name__ == "__main__":
    main()
