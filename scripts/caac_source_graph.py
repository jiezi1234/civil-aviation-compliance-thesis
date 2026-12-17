"""An offline, source-scoped graph. There is deliberately no legal-version inference."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/caac"
ART = DATA / "articles-v1-2026-12-15"
RAW = DATA / "2026-12-15"
OUT = DATA / "graph-foundation-v1"
DB = OUT / "来源图.sqlite3"
REPORT = OUT / "来源图核验.json"
SNAPSHOT = "0ecf9b559eff0bf4f7c440a0506ead6506274be2b876f2e2de04750cc984bc10"
CITE = re.compile(r"本(?:规定|规则|办法|法|条例|细则|程序|规范|准则|规章|通告|标准)\s*"
                  r"(第[一二三四五六七八九十百千〇零两0-9０-９.．]+条)")
TABLES = ("publication", "carrier", "clause", "piece", "citation_hint")
SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE publication(
 source_id TEXT PRIMARY KEY, title TEXT NOT NULL, section TEXT NOT NULL, catalog_code TEXT,
 catalog_status TEXT, publication_url TEXT NOT NULL);
CREATE TABLE carrier(
 doc_version_id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES publication,
 file_sha256 TEXT NOT NULL, path TEXT NOT NULL, url TEXT NOT NULL, member TEXT);
CREATE TABLE clause(
 unit_id TEXT PRIMARY KEY, doc_version_id TEXT NOT NULL REFERENCES carrier, label TEXT NOT NULL,
 heading_path TEXT, body_text TEXT NOT NULL, body_sha256 TEXT NOT NULL, page_start INTEGER, page_end INTEGER,
 flags TEXT, review_status TEXT NOT NULL CHECK(review_status='pending'), lineage TEXT NOT NULL,
 UNIQUE(doc_version_id,label));
CREATE TABLE piece(
 chunk_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL REFERENCES clause, context_end INTEGER NOT NULL,
 evidence_start INTEGER NOT NULL, evidence_end INTEGER NOT NULL, quote_sha256 TEXT NOT NULL,
 CHECK(0<=context_end AND context_end<=evidence_start AND evidence_start<evidence_end));
CREATE TABLE citation_hint(
 origin TEXT NOT NULL REFERENCES clause, start INTEGER NOT NULL, stop INTEGER NOT NULL,
 quote TEXT NOT NULL, target_label TEXT NOT NULL, target TEXT REFERENCES clause,
 reason TEXT NOT NULL, PRIMARY KEY(origin,start));
CREATE INDEX on_carrier ON carrier(source_id);
CREATE INDEX on_piece ON piece(parent_id);
CREATE INDEX on_title ON publication(title);
CREATE INDEX on_body ON clause(body_sha256);
CREATE VIEW source_edges AS
 SELECT source_id src,'FILE_AT_SOURCE' kind,doc_version_id dst FROM carrier
 UNION ALL SELECT doc_version_id,'CONTAINS',unit_id FROM clause;
CREATE VIEW evidence AS SELECT * FROM clause JOIN carrier USING(doc_version_id)
 JOIN publication USING(source_id);
CREATE VIEW same_text AS SELECT body_sha256, count(*) AS copies, count(DISTINCT source_id) AS sources
 FROM evidence GROUP BY body_sha256 HAVING count(DISTINCT source_id)>1;
"""


class Invalid(ValueError):
    """A data invariant failed. Never turn a failed lookup into a positive assertion."""


def ensure(condition, message):
    if not condition:
        raise Invalid(message)


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, value):
    payload = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        tmp_path = Path(tmp) / path.name
        tmp_path.write_bytes(payload)
        tmp_path.replace(path)


def readonly(path=DB):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA trusted_schema=OFF")
    return conn


def check_db(conn):
    ensure([r[0] for r in conn.execute("PRAGMA integrity_check")] == ["ok"], "SQLite integrity")
    ensure(conn.execute("PRAGMA foreign_key_check").fetchone() is None, "Orphaned graph item")


def verify_file(row):
    path = (RAW / row["path"]).resolve()
    ensure(RAW.resolve() in path.parents and path.is_file(), "Original file unavailable")
    ensure(file_sha(path) == row["file_sha256"], "Original file hash changed")


def span(text, start, stop, expected):
    ensure(type(start) is int and type(stop) is int and 0 <= start < stop <= len(text)
           and text[start:stop] == expected and expected.strip(), "Unanchored span")
    return [start, stop, expected]


def get_clause(db, key, *, verify=True):
    row = db.execute("SELECT * FROM evidence WHERE unit_id=?", (key,)).fetchone()
    ensure(row is not None, "Unknown clause")
    row = dict(row)
    ensure(row["body_sha256"] == digest(row["body_text"]), "Corrupt text")
    if verify:
        verify_file(row)
    return row


def cite(row, start=0, stop=None):
    text = row["body_text"]
    stop = len(text) if stop is None else stop
    excerpt = span(text, start, stop, text[start:stop])
    keys = ("source_id", "title", "doc_version_id", "file_sha256", "unit_id", "body_sha256",
            "label", "url", "page_start", "page_end", "review_status", "flags")
    return dict(**{k: row[k] for k in keys}, span=excerpt, authority="source_only")


def read_piece(db, key):
    x = db.execute("SELECT * FROM piece WHERE chunk_id=?", (key,)).fetchone()
    ensure(x is not None, "Unknown chunk")
    row = get_clause(db, x["parent_id"])
    evidence = cite(row, x["evidence_start"], x["evidence_end"])
    ensure(digest(evidence["span"][2]) == x["quote_sha256"], "Corrupt evidence")
    return dict(chunk_id=key, context_only=row["body_text"][:x["context_end"]], evidence=evidence)


def lookup(db, label, *, version=None, title=None):
    ensure(label and (version or title), "Provide an exact title or a carrier ID")
    sql = """SELECT unit_id,doc_version_id,label,title FROM evidence WHERE label=?
             AND (? IS NULL OR doc_version_id=?) AND (? IS NULL OR title=?) ORDER BY unit_id"""
    rows = [dict(r) for r in db.execute(sql, (label, version, version, title, title))]
    if len(rows) != 1:
        return dict(status="ambiguous" if rows else "missing", candidates=rows)
    row = get_clause(db, rows[0]["unit_id"])
    return dict(status="source_only", evidence=cite(row),
                hints=[dict(x) for x in db.execute(
                    "SELECT * FROM citation_hint WHERE origin=? ORDER BY start", (row["unit_id"],))])


def citations(text, uid, labels):
    # Only the explicit first article. Do not expand ranges, lists or implicit references.
    for m in CITE.finditer(text):
        target = labels.get(m[1])
        reason = "missing_in_carrier" if not target else "self" if target == uid else "pending"
        yield uid, m.start(), m.end(), m[0], m[1], target if reason == "pending" else None, reason


def source_row(x, original, excluded):
    uid = x["unit_id"]
    ensure(uid not in excluded and excluded.isdisjoint(x["alternate_ids"] + x["source_unit_ids"]), uid)
    ensure(x["source_unit_ids"] and uid.startswith(x["doc_version_id"] + ":")
           and x["doc_version_id"].startswith(x["source_id"] + ":")
           and x["review_status"] == "pending" and digest(x["body_text"]) == x["body_sha256"], uid)
    for i, parent in enumerate(x["source_unit_ids"]):
        r = original.execute("SELECT doc_version_id,body_text,body_sha256 FROM units WHERE unit_id=?",
                             (parent,)).fetchone()
        ensure(r and r[0] == x["doc_version_id"] and digest(r[1]) == r[2], uid + " original parent")
        if not i:
            ensure(x["source_body_sha256"] == r[2], uid + " original hash")
            if x.get("candidate_id"):
                a, b = x["raw_start"], x["raw_end"]
                ensure(0 <= a < b <= len(r[1]) and digest(r[1][a:b]) == x["raw_slice_sha256"],
                       uid + " recovered slice")
    keys = ("source_unit_ids", "source_body_sha256", "alternate_ids", "edit", "candidate_id",
            "raw_start", "raw_end", "raw_slice_sha256")
    return pack({k: x.get(k) for k in keys})


def pieces(x, chunks):
    text, uid, stop = x["body_text"], x["unit_id"], 0
    for i, piece in enumerate(x["chunks"], 1):
        h, a, b = (piece[k] for k in ("context_end", "evidence_start", "evidence_end"))
        cid = f"{uid}:C{i:04d}"
        ensure(0 <= h <= a < b <= len(text) and stop <= a and not text[max(h, stop):a].strip(), cid)
        quote = text[a:b]
        exact = (text[:h] + "\n" if h else "") + quote
        ensure(piece["search_text"] == exact and tuple(next(chunks)) == (cid, uid, h, a, b, exact), cid)
        yield cid, uid, h, a, b, digest(quote)
        stop = b
    ensure(stop and not text[stop:].strip(), uid + " incomplete chunks")


def insert_once(db, table, fields, seen):
    key = fields[0]
    if key in seen:
        ensure(fields == seen[key], "Conflicting source metadata " + key)
        return False
    db.execute(f"INSERT INTO {table} VALUES ({','.join('?' for _ in fields)})", fields)
    seen[key] = fields
    return True


def populate(db, corpus, original):
    path = ART / "条文集.jsonl"
    ensure(file_sha(path) == SNAPSHOT, "Article release drift")
    with (DATA / "review4-2026-12-15/暂缓抽取.csv").open(encoding="utf-8-sig", newline="") as f:
        excluded = {x["单元ID"] for x in csv.DictReader(f)}
    ensure(len(excluded) == 35, "Exclusion list drift")
    check_db(corpus)
    db.executescript(SCHEMA)
    sources, carriers, labels = {}, {}, {}
    sql = iter(corpus.execute("SELECT * FROM units ORDER BY rowid"))
    chunks = iter(corpus.execute("SELECT * FROM chunks ORDER BY rowid"))
    with path.open(encoding="utf8") as f:
        for x, stored in zip(map(json.loads, f), sql, strict=True):
            uid, v, sid = x["unit_id"], x["doc_version_id"], x["source_id"]
            for key in stored.keys():
                expect = x.get(key)
                ensure((json.loads(stored[key]) if isinstance(expect, list) else stored[key]) == expect,
                       uid + " " + key)
            lineage = source_row(x, original, excluded)
            insert_once(db, "publication", (sid, x["title"], x["section"], x["catalog_code"],
                        x["catalog_status"], x["publication_url"]), sources)
            if insert_once(db, "carrier", (v, sid, x["file_sha256"], x["path"], x["url"], x["member"]), carriers):
                verify_file(x)
            labels.setdefault(v, {})[x["label"]] = uid
            db.execute("INSERT INTO clause VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (uid, v, x["label"], pack(x["heading_path"]), x["body_text"], x["body_sha256"],
                        x["page_start"], x["page_end"], x["flags"], x["review_status"], lineage))
            db.executemany("INSERT INTO piece VALUES (?,?,?,?,?,?)", pieces(x, chunks))
    ensure(next(chunks, None) is None, "Unused chunks")
    for uid, v, text in db.execute("SELECT unit_id,doc_version_id,body_text FROM clause"):
        db.executemany("INSERT INTO citation_hint VALUES (?,?,?,?,?,?,?)", citations(text, uid, labels[v]))


def logical_sha(db):
    """Compare a canonical stream across operating systems, independent of file layout."""
    h = hashlib.sha256()
    for table in TABLES:
        h.update((table + "\n").encode())
        for row in db.execute(f"SELECT * FROM {table} ORDER BY 1,2"):
            h.update((pack(tuple(row)) + "\n").encode())
    for row in db.execute("SELECT * FROM source_edges ORDER BY 1,2,3"):
        h.update((pack(tuple(row)) + "\n").encode())
    return h.hexdigest()


def audit(db):
    check_db(db)
    count = {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}
    ensure([count[t] for t in TABLES[:4]] == [368, 376, 18222, 28982], "Unexpected coverage")
    kinds = dict(db.execute("SELECT kind,count(*) FROM source_edges GROUP BY 1"))
    ensure(kinds == {"FILE_AT_SOURCE": 376, "CONTAINS": 18222}, "Unexpected structural links")
    copies = db.execute("SELECT count(*),sum(copies) FROM same_text").fetchone()
    pending = dict(db.execute("SELECT reason,count(*) FROM citation_hint GROUP BY reason"))
    broken = db.execute("""SELECT count(*) FROM citation_hint h JOIN clause a ON a.unit_id=h.origin
        LEFT JOIN clause b ON b.unit_id=h.target
        WHERE substr(a.body_text,h.start+1,h.stop-h.start)!=h.quote OR
        (h.reason='pending' AND (b.unit_id IS NULL OR a.doc_version_id!=b.doc_version_id
          OR b.label!=h.target_label OR a.unit_id=b.unit_id)) OR
        (h.reason!='pending' AND h.target IS NOT NULL)""").fetchone()[0]
    ensure(not broken, "Unanchored or cross-carrier citation")
    recovered = sum(json.loads(x[0])["candidate_id"] is not None for x in db.execute("SELECT lineage FROM clause"))
    ensure(recovered == 10, "Recovery mismatch")
    ambiguous = db.execute("""SELECT count(*) FROM (SELECT title,label FROM evidence
        GROUP BY title,label HAVING count(*)>1)""").fetchone()[0]
    return dict(version=1, article_sha256=SNAPSHOT, logical_sha256=logical_sha(db), counts=count,
                source_edges=kinds, citation_candidates=pending, recovered=recovered, excluded=35,
                same_text=dict(groups=copies[0], units=copies[1]), ambiguous_title_label=ambiguous,
                sections=dict(db.execute("SELECT section,count(*) FROM evidence GROUP BY section")),
                review=dict(db.execute("SELECT review_status,count(*) FROM clause GROUP BY 1")),
                legal_identities_confirmed=0, approved_business_claims=0)


def verify(db):
    expected = json.loads(REPORT.read_bytes())
    ensure(audit(db) == expected, "Graph report does not match")
    for row in db.execute("SELECT path,file_sha256 FROM carrier"):
        verify_file(row)
    return expected


def build():
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        new = Path(tmp) / DB.name
        with closing(sqlite3.connect(new)) as db, closing(readonly(ART / "corpus.sqlite3")) as corpus, \
                closing(readonly(RAW / "corpus.sqlite3")) as original, db:
            populate(db, corpus, original)
        with closing(readonly(new)) as check:
            report = audit(check)
        new.replace(DB)
        save(REPORT, report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_mutually_exclusive_group(required=True)
    cmd.add_argument("--build", action="store_true")
    cmd.add_argument("--verify", action="store_true")
    cmd.add_argument("--unit")
    cmd.add_argument("--chunk")
    cmd.add_argument("--label")
    parser.add_argument("--version")
    parser.add_argument("--title")
    options = parser.parse_args()
    if options.build:
        result = build()
    else:
        with closing(readonly()) as conn:
            result = verify(conn)
            if options.unit:
                result = cite(get_clause(conn, options.unit))
            elif options.chunk:
                result = read_piece(conn, options.chunk)
            elif options.label:
                result = lookup(conn, options.label, version=options.version, title=options.title)
    print(pack(result))
