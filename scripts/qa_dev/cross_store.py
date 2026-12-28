"""Append-only development projection in the existing Neo4j database and bounded reads."""
from collections import defaultdict
from contextlib import contextmanager
from time import monotonic

from neo4j import READ_ACCESS
from neo4j.exceptions import DriverError, Neo4jError

import caac_neo4j_import as neo
import caac_source_graph as sg
from .cross_index import KINDS, TAG

# The same result shape is used for in-transaction verification and online reads.
COLUMNS = """
RETURN type(r) AS kind, properties(r) AS props,
       a{.caac_key,.caac_import,.unit_id,.doc_version_id,.label,.body_sha256,.body_text,.review_status} AS src,
       b{.caac_key,.caac_import,.unit_id,.doc_version_id,.label,.body_sha256,.body_text,.review_status} AS dst
LIMIT $limit"""
CHECK = "MATCH (a)-[r]->(b) WHERE r.caac_import=$tag " + COLUMNS
NEXT = """
UNWIND $seeds AS uid
MATCH (a:Clause {caac_key:uid})-[r]->(b:Clause)
WHERE r.caac_import=$tag AND type(r) IN $relations
""" + COLUMNS
MAX_BATCH = 512


class Offline(Exception):
    pass


class LimitReached(Exception):
    pass


def check_row(catalog, record):
    p = record["props"]
    key = p.get("caac_key")
    link = catalog.links.get(key)
    sg.ensure(link and record["kind"] == link.kind and p == link.properties(catalog.release),
              "Unknown or altered cross-clause link")
    for slot, uid in (("src",link.src),("dst",link.dst)):
        actual = record[slot]
        row = catalog.rows[uid]
        sg.ensure(actual.get("caac_key")==uid and actual.get("caac_import")==neo.TAG
                  and all(actual.get(k)==row[k] for k in ("unit_id","doc_version_id","label",
                                                          "body_sha256","body_text","review_status")),
                  "Cross-clause endpoint drift")
    return key


def check_all(tx, catalog):
    seen = set()
    for record in tx.run(CHECK,tag=TAG,limit=len(catalog.links)+1):
        key = check_row(catalog,record)
        sg.ensure(key not in seen,"Duplicate cross-clause link")
        seen.add(key)
    return seen


def install(tx, catalog, write=False):
    """All new links or none. Existing links must match exactly, including evidence."""
    seen = check_all(tx,catalog)
    missing = sorted(set(catalog.links)-seen)
    if not write:
        sg.ensure(not missing,"Cross-clause layer incomplete")
        return 0
    groups = defaultdict(list)
    for key in missing:
        link = catalog.links[key]
        groups[link.kind].append(dict(src=link.src,dst=link.dst,props=link.properties(catalog.release)))
    for kind,items in groups.items():
        sg.ensure(kind in KINDS, "Relationship not allowed")
        statement = """
        UNWIND $batch AS item
        MATCH (a:Clause {caac_import:$tag, caac_key:item.src})
        MATCH (b:Clause {caac_import:$tag, caac_key:item.dst})
        CREATE (a)-[r:LINK_TYPE]->(b)
        SET r=item.props
        RETURN count(r) AS n
        """.replace("LINK_TYPE",kind)
        for i in range(0,len(items),200):
            batch = items[i:i+200]
            made = tx.run(statement,tag=neo.TAG,batch=batch).single(strict=True)["n"]
            sg.ensure(made==len(batch),"Missing import endpoint")
    sg.ensure(check_all(tx,catalog)==set(catalog.links),"Post-write verification failed")
    return len(missing)


class GraphReader:
    """Every batch is a real query. The catalog rejects drift, it cannot supply missing hops."""
    def __init__(self, catalog, settings):
        self.catalog, self.settings = catalog, settings

    @contextmanager
    def open(self, budget):
        start = monotonic()
        try:
            with neo.connect(self.settings,timeout=budget) as driver, driver.session(
                    database="neo4j",default_access_mode=READ_ACCESS,fetch_size=128) as session:
                with session.begin_transaction(timeout=budget) as tx:
                    def read(seeds, relations):
                        if monotonic()-start >= budget:
                            raise TimeoutError
                        expected = {key for uid in seeds for key in self.catalog.outgoing.get(uid,())
                                    if self.catalog.links[key].kind in relations}
                        if len(expected)>MAX_BATCH:
                            raise LimitReached
                        found = {}
                        for row in tx.run(NEXT,seeds=sorted(seeds),relations=sorted(relations),
                                          tag=TAG,limit=MAX_BATCH+1):
                            key = check_row(self.catalog,row)
                            sg.ensure(key not in found and key in expected, "Unexpected graph path")
                            found[key] = self.catalog.links[key]
                        sg.ensure(set(found)==expected,"Missing link in active version")
                        return [found[k] for k in sorted(found)]
                    yield read
        except (DriverError,Neo4jError,OSError,KeyError) as exc:
            if isinstance(exc,TimeoutError) or monotonic()-start>=budget or "TimedOut" in str(getattr(exc,"code","")):
                raise TimeoutError from None
            raise Offline from None
