"""Read-only graph adapter and an explicitly separate, curated cross-clause adapter."""
from neo4j import READ_ACCESS, Query
from neo4j.exceptions import Neo4jError, DriverError
from caac_source_graph import ensure, Invalid
import caac_neo4j_import as imp
import caac_qa_paths as fixture

ROLES = imp.BUSINESS_RELS - {"HAS_VERSION","CONTAINS","STATES"}
CROSS = {row[1] for row in fixture.RULES}
RELATIONS = sorted(ROLES | CROSS | {"STATES"})

# No question text or model output is interpolated in Cypher.
READ = """
UNWIND $uids AS uid
MATCH (s:Clause {caac_key:uid})<-[trace:SOURCE_CLAUSE]-(v:ClauseVersion)
      -[e:STATES]->(a:Requirement)
WHERE s.caac_import=$tag AND v.caac_import=$tag
OPTIONAL MATCH (a)-[r]->(b)
WHERE $depth >= 2 AND type(r) IN $relations
RETURN s.unit_id AS uid,s.body_sha256 AS sha,properties(trace) AS trace,
       properties(v) AS clause,properties(e) AS states,properties(a) AS action,
       type(r) AS role,properties(r) AS edge,labels(b) AS labels,properties(b) AS target
"""


class Unavailable(Exception):
    pass


def verified_path(corpus, row):
    uid = row["uid"]
    ensure(corpus.rows[uid]["body_sha256"] == row["sha"], "Graph source mismatch")
    plan = corpus.plan
    def node(prop, kind):
        ensure(plan.nodes.get(prop["caac_key"]) == (kind,prop) and prop["unit_id"]==uid
               and prop["review_status"]=="pending" and prop["published"] is False, "Node changed")
        return prop["caac_key"]
    def edge(prop, kind, left, right):
        ensure(plan.edges.get(prop["caac_key"]) == (kind,left,right,prop), "Edge changed")
    clause, action = row["clause"], row["action"]
    cid = node(clause,"ClauseVersion")
    aid = node(action,"Requirement")
    edge(row["trace"],"SOURCE_CLAUSE",cid,uid)
    edge(row["states"],"STATES",cid,aid)
    trail = [dict(relation="STATES", assertion=row["states"]["caac_key"],
                  evidence=row["states"]["evidence_ids"], target=action["action_text"])]
    if row["role"]:
        ensure(row["role"] in ROLES and len(row["labels"])==1, "Unknown role")
        target = row["target"]
        end = node(target,row["labels"][0])
        e = row["edge"]
        edge(e,row["role"],aid,end)
        trail.append(dict(relation=row["role"], assertion=e["caac_key"],evidence=e["evidence_ids"],
                          target=target.get("description",target["name"])))
    return dict(source="neo4j", unit_id=uid, sample_id=clause["sample_id"], review="pending",
                steps=trail, focus_start=action["focus_start"])


def live_paths(settings, corpus, seeds, request):
    if "STATES" not in request.relations:
        return []
    uids = [k for k in seeds if not corpus.samples[k].startswith("fixture/")]
    if not uids:
        return []
    try:
        with imp.connect(settings) as driver, driver.session(database="neo4j",default_access_mode=READ_ACCESS) as s:
            rows = s.run(Query(READ,timeout=4.0), uids=uids, tag=imp.TAG, depth=request.hops,
                         relations=sorted(set(request.relations)&ROLES))
            result = [verified_path(corpus, row) for row in rows]
    except (Neo4jError,DriverError,OSError,KeyError) as exc:
        raise Unavailable(type(exc).__name__) from None
    ensure({r["unit_id"] for r in result}==set(uids),"Graph snapshot incomplete")
    return result


def curated(corpus, seed, request):
    """Never follow an unconfirmed factual premise or invent links from a citation hint."""
    names = {r["unit_id"]:k for k,r in corpus.records.items()}
    key = names.get(seed)
    paths, blocked = [], set()
    if key is None:
        return paths,blocked
    for dest in corpus.records:
        if dest == key:
            continue
        for chain in fixture.search(corpus.records,corpus.edges,key,dest,request.hops):
            if not all(edge["kind"] in request.relations for edge in chain):
                continue
            needs = {name:True for e in chain for name in e["needs"]}
            if dest in ("deadline","channel"):
                needs.update(emergency=True,is_atc=False)
            missing = [k for k,want in needs.items() if request.facts.get(k) is None]
            if missing or any(request.facts.get(k) is not val for k,val in needs.items()):
                blocked.update(missing or ["scope_mismatch"])
                continue
            steps = [dict(relation=e["kind"],target=corpus.records[e["end"]]["unit_id"],
                          evidence=[dict(unit_id=p["unit_id"],span=p["span"]) for p in e["evidence"]])
                     for e in chain]
            paths.append(dict(source="curated",unit_id=seed,review="pending",steps=steps))
    return sorted(paths,key=lambda p:-len(p["steps"])), blocked


def ranked_paths(paths, intent, terms):
    preferred = {"actor":{"RESPONSIBLE","NOTIFIES","ENFORCED_BY","TARGETS_PARTY"},
                 "condition":{"REQUIRES_CONDITION","EXCEPT_WHEN"}}
    def key(path):
        labels = [s["target"] for s in path["steps"]]
        hits = sum(len(w) for w in terms if any(w in label or label in w for label in labels))
        return (-hits,-int(path["steps"][-1]["relation"] in preferred.get(intent,set())),
                path["focus_start"],path["steps"][-1]["assertion"])
    return sorted(paths,key=key)
