"""Reproducible, unpublished clause links derived only from versioned development texts."""
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
import json
import re

import caac_holdout as clean
import caac_neo4j_import as neo
import caac_quality as quality
import caac_source_graph as sg
from caac_qa_reserve import near
from .corpus import RESERVE

from .cross_citations import (EXTENSION, LABEL, NUMBER, mentions, normalized, qualifier_at)
from .cross_scope import item_markers, item_scopes

TAG = "caac-clause-links-v2"
KINDS = ("REFERS_TO", "REFINES_PROCEDURE", "SPECIFIES_DEADLINE")


def article(label):
    tag = normalized(label)
    value = quality.number(tag)
    return f"第{value}条" if value is not None else tag


def eligible(db):
    """Use the same protected family and text exclusions for every endpoint and support."""
    reserved = json.loads(RESERVE.read_bytes())["entries"]
    sg.ensure(len({r["family_sha256"] for r in reserved}) == 120, "Unexpected holdout set")
    banned = {k:{r[k] for r in reserved} for k in
              ("source_id","doc_version_id","file_sha256","body_sha256","family_sha256")}
    names, copies = set(), set()
    for entry in reserved:
        r = db.execute("SELECT * FROM evidence WHERE unit_id=?", (entry["unit_id"],)).fetchone()
        sg.ensure(r and all(r[k] == entry[k] for k in ("source_id","doc_version_id","file_sha256","body_sha256"))
                  and clean.digest(clean.family(r["title"])) == entry["family_sha256"], "Holdout drift")
        names.add(clean.family(r["title"]))
        copies.add(clean.digest(clean.article(r["body_text"])))
    titles = defaultdict(set)
    allowed = set()
    for r in db.execute("SELECT * FROM publication JOIN carrier USING(source_id)"):
        # Count even excluded carriers. An exclusion must never resolve an ambiguity.
        titles[normalized(r["title"])].add(r["doc_version_id"])
        name = clean.family(r["title"])
        if not name or any(r[k] in banned[k] for k in ("source_id","doc_version_id","file_sha256")):
            continue
        if clean.digest(name) in banned["family_sha256"] or any(near(name,n) for n in names):
            continue
        allowed.add(r["doc_version_id"])
    rows = {r["unit_id"]:dict(r) for r in db.execute("SELECT * FROM evidence ORDER BY unit_id")
            if r["doc_version_id"] in allowed and r["body_sha256"] not in banned["body_sha256"]
            and clean.digest(clean.article(r["body_text"])) not in copies}
    return rows, titles


def proof(row, start, stop, role):
    body = row["body_text"]
    sg.ensure(sg.digest(body) == row["body_sha256"], "Broken source")
    return dict(unit_id=row["unit_id"], version=row["doc_version_id"],
                body_sha256=row["body_sha256"], file_sha256=row["file_sha256"],
                role=role, span=sg.span(body,start,stop,body[start:stop]))


def match_proof(row, match, role, group=0):
    return proof(row, *match.span(group), role)


@dataclass(frozen=True)
class Link:
    src: str
    dst: str
    kind: str
    rule: str
    reason: str
    evidence: tuple
    requires: tuple = ()
    qualifier: str = ""

    def __post_init__(self):
        sg.ensure(self.src!=self.dst and self.kind in KINDS, "Bad link")
        sg.ensure(len(self.evidence)>=2 and [p["unit_id"] for p in self.evidence[:2]]==[self.src,self.dst],
                  "Both link endpoints need evidence")

    @property
    def key(self):
        return "cl-"+sg.digest(sg.pack(asdict(self)))

    def properties(self, release):
        return dict(caac_import=TAG, layer="cross_candidate", caac_key=self.key,
                    release_id=release, rule=self.rule, reason=self.reason,
                    qualifier=self.qualifier, conditions=sg.pack(dict(self.requires)),
                    evidence_json=sg.pack(self.evidence), quote=self.evidence[0]["span"][2],
                    review_status="pending", published=False)


def allows_next(link, target, offset):
    """An explicit point in a list cannot justify following a different item's citation."""
    return not link.qualifier or any(a<=offset<b for a,b in item_scopes(link.qualifier,target["body_text"]))


def reference(origin, target, start, stop, rule, counts, *, inside=""):
    if origin["unit_id"] == target["unit_id"]:
        counts["self"] += 1
        return
    source = origin["body_text"]
    if EXTENSION.match(source,stop):
        counts["article_extension"] += 1
        return
    part = qualifier_at(source,stop)
    if part is None:
        counts["unparsed_scope"] += 1
        return
    qualifier = (inside+part).strip()
    end = stop+len(part)
    address = re.match(r"\s*"+LABEL,target["body_text"])
    if (not address or article(address[0])!=article(target["label"])
            or EXTENSION.match(target["body_text"],address.end())):
        counts["unverified_header"] += 1
        return
    desc = {"internal":"同一文件版本中的明确条号", "named":"原文明写的文件名和条号",
            "bare":"同版条号与引用语境", "chapter":"同版章节与明确条号",
            "listed":"同一引用中逐一列明的条号"}[rule]
    text = target["body_text"]
    lead = re.search("[。；：\\n]",text[address.end():])
    lead_end = min(len(text),address.end()+160,address.end()+lead.end() if lead else len(text))
    support = [proof(target,a,b,"被引项") for a,b in item_scopes(qualifier,text)]
    yield Link(origin["unit_id"],target["unit_id"],"REFERS_TO",rule,desc,
               (proof(origin,start,end,"引用原文"), proof(target,0,lead_end,"目标条文开头"),*support),
               qualifier=qualifier)


def chapter_conflict(row, target, mention):
    """Do not resolve a literal chapter to a known different chapter."""
    prefix = normalized(row["body_text"][mention.start:mention.end])
    kind = "章" if "章" in prefix else "节"
    pattern = re.compile(rf"(?:第{NUMBER}|[A-Z]){kind}")
    def identified(record):
        headings = json.loads(record.get("heading_path") or "[]")
        return next((m[0] for h in headings if (m:=pattern.match(normalized(h)))),None)
    expected = identified(row) if prefix.startswith("本"+kind) else None
    if match := pattern.search(prefix):
        expected = match[0]
    actual = identified(target)
    return expected and actual and actual!=expected


def direct(rows, titles, db, counts):
    labels = defaultdict(list)
    for uid,row in rows.items():
        labels[row["doc_version_id"],article(row["label"])].append(uid)
    # Count even omitted clauses in a version. Removing one of two identical
    # numbers from development must not make the remaining one unambiguous.
    all_labels = Counter((r["doc_version_id"],article(r["label"])) for r in
                         db.execute("SELECT doc_version_id,label FROM clause"))
    for row in rows.values():
        for mention in mentions(row["body_text"],counts):
            version = row["doc_version_id"]
            if mention.title:
                versions = titles.get(normalized(mention.title),set())
                if len(versions)!=1:
                    counts["title_missing_or_ambiguous"] += 1
                    continue
                version, = versions
            key = version,article(mention.label)
            uids = labels.get(key,())
            if len(uids)!=1 or all_labels[key]!=1:
                counts["article_missing_or_ambiguous"] += 1
                continue
            target = rows[uids[0]]
            if mention.rule=="chapter" and chapter_conflict(row,target,mention):
                counts["chapter_mismatch"] += 1
                continue
            if (mention.code and
                    clean.canonical(mention.code).lower()!=clean.canonical(target["catalog_code"] or "").lower()):
                counts["version_code_unconfirmed"] += 1
                continue
            yield from reference(row,target,mention.start,mention.end,mention.rule,counts,
                                 inside=mention.inside)


class Catalog:
    """Local expectations for validation. The serving search reads Neo4j on every hop."""
    def __init__(self, rows, links, rejected=None):
        self.rows = rows
        self.links, self.outgoing = {}, defaultdict(list)
        self.rejected = rejected or Counter()
        self.titles = defaultdict(list)
        for uid,row in rows.items():
            self.titles[normalized(row["title"]),article(row["label"])].append(uid)
        for edge in links:
            key = edge.key
            sg.ensure(key not in self.links, "Duplicate link")
            for item in edge.evidence:
                row = rows[item["unit_id"]]
                sg.ensure(proof(row,*item["span"][:2],item["role"]) == item, "Broken proof")
            self.links[key] = edge
            self.outgoing[edge.src].append(key)
        self.release = sg.digest(sg.pack([TAG,neo.SOURCE_SHA,sg.file_sha(RESERVE),sorted(self.links)]))
        self.members = {p["unit_id"] for e in self.links.values() for p in e.evidence}

    @classmethod
    def build(cls):
        from .cross_business import business
        counts = Counter()
        with closing(sg.readonly()) as db:
            sg.ensure(sg.logical_sha(db)==neo.SOURCE_SHA, "Source version mismatch")
            rows,titles = eligible(db)
            links = list(direct(rows,titles,db,counts))
        links.extend(business(rows,counts))
        return cls(rows,links,counts)

    def describe(self):
        return dict(release_id=self.release, clauses=len(self.rows),
                    sources=len({r["source_id"] for r in self.rows.values()}),
                    carriers=len({r["doc_version_id"] for r in self.rows.values()}),
                    linked_and_support=len(self.members), starts=len(self.outgoing),
                    edges=len(self.links), by_rule=dict(Counter(e.rule for e in self.links.values())),
                    by_type=dict(Counter(e.kind for e in self.links.values())),
                    excluded=dict(self.rejected), published=False)

    def clause(self,uid):
        sg.ensure(uid in self.members, "Not part of the link graph")
        with closing(sg.readonly()) as db:
            row = sg.get_clause(db,uid)
        sg.ensure(row==self.rows[uid], "Linked clause drift")
        return dict(sg.cite(row),sample_id="cross/"+row["doc_version_id"])
