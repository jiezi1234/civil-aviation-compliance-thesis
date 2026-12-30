"""Read-only Neo4j adapter for within-clause candidate actions and roles."""
from neo4j import READ_ACCESS, Query
from neo4j.exceptions import Neo4jError, DriverError
from caac_source_graph import ensure
import caac_neo4j_import as imp
from .cross_index import KINDS

ROLES = imp.BUSINESS_RELS - {"HAS_VERSION","CONTAINS","STATES"}
CROSS = set(KINDS)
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


def live_paths(settings, corpus, seeds, request, *, timeout=4.0):
    if "STATES" not in request.relations:
        return []
    # Expanded retrieval also returns source-only clauses with no business projection.
    uids = [k for k in seeds if k in corpus.samples and not corpus.samples[k].startswith("fixture/")]
    if not uids:
        return []
    try:
        with imp.connect(settings,timeout=timeout) as driver, driver.session(database="neo4j",default_access_mode=READ_ACCESS) as s:
            rows = s.run(Query(READ,timeout=timeout), uids=uids, tag=imp.TAG, depth=request.hops,
                         relations=sorted(set(request.relations)&ROLES))
            result = [verified_path(corpus, row) for row in rows]
    except (Neo4jError,DriverError,OSError) as exc:
        if isinstance(exc,TimeoutError) or "TimedOut" in str(getattr(exc,"code","")):
            raise TimeoutError from None
        raise Unavailable from None
    ensure({r["unit_id"] for r in result}==set(uids),"Graph snapshot incomplete")
    return result


def ranked_paths(paths, intent, terms):
    preferred = {"actor":{"RESPONSIBLE","NOTIFIES","ENFORCED_BY","TARGETS_PARTY"},
                 "condition":{"REQUIRES_CONDITION","EXCEPT_WHEN"}}
    def key(path):
        labels = [s["target"] for s in path["steps"]]
        hits = sum(len(w) for w in terms if any(w in label or label in w for label in labels))
        return (-hits,-int(path["steps"][-1]["relation"] in preferred.get(intent,set())),
                path["focus_start"],path["steps"][-1]["assertion"])
    return sorted(paths,key=key)
