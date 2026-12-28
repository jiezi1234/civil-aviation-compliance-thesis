"""Reproducible, unpublished clause links derived only from versioned development texts."""
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
import json
import re
import unicodedata

import caac_holdout as clean
import caac_neo4j_import as neo
import caac_quality as quality
import caac_source_graph as sg
from caac_qa_reserve import near
from .corpus import RESERVE

TAG = "caac-clause-links-v1"
KINDS = ("REFERS_TO", "REFINES_PROCEDURE", "SPECIFIES_DEADLINE")
NUMBER = r"[一二三四五六七八九十百千〇零两0-9０-９.．]+"
LABEL = rf"第\s*{NUMBER}\s*条"
TITLED = re.compile(rf"《(?P<title>[^《》\n]{{2,90}})》\s*(?:[（(](?P<code>[^()（）《》\n]{{1,80}})[）)]\s*)?(?P<label>{LABEL})")
ITEM = r"[（(][一二三四五六七八九十百零0-9０-９]+[）)]"
CLAUSE_PART = rf"(?:第?{ITEM}|第{NUMBER})"
GROUP = rf"{CLAUSE_PART}(?:\s*[、，至]\s*{CLAUSE_PART})*"
QUALIFIER = re.compile(rf"\s*(?:{GROUP}款)?(?:{GROUP}项)?")
MARKER = re.compile(rf"(?m)^\s*({ITEM})")


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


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


def item_markers(text):
    # A wrapped reference such as “第（三）、\n（四）项” is not a fourth list item.
    return [m for m in MARKER.finditer(text)
            if not text[:m.start()].rstrip().endswith(("、","至","第","和","及"))]


def item_scopes(qualifier, text):
    # Paragraph breaks are not reliable enough to continue through a 款 restriction.
    # Ranges are never expanded. A link to that article is still displayed verbatim.
    if not qualifier or "款" in qualifier or "至" in qualifier:
        return []
    wanted = {normalized(x) for x in re.findall(ITEM,qualifier)}
    wanted.update("("+normalized(x)+")" for x in re.findall(rf"第({NUMBER})",qualifier))
    items = item_markers(text)
    labels = [normalized(m[1]) for m in items]
    if not wanted or any(labels.count(k)!=1 for k in wanted):
        return []
    return [(m.start(),items[i+1].start() if i+1<len(items) else len(text))
            for i,m in enumerate(items) if labels[i] in wanted]


def allows_next(link, target, offset):
    """An explicit point in a list cannot justify following a different item's citation."""
    return not link.qualifier or any(a<=offset<b for a,b in item_scopes(link.qualifier,target["body_text"]))


def reference(origin, target, start, stop, rule, counts):
    if origin["unit_id"] == target["unit_id"]:
        counts["self"] += 1
        return
    source = origin["body_text"]
    if re.match(r"\s*之[一二三四五六七八九十]",source[stop:]):
        counts["article_extension"] += 1
        return
    # Keep the exact article address. Never create implied edges for a range or a list.
    m = QUALIFIER.match(source,stop)
    qualifier = m[0].strip()
    end = m.end() if qualifier else stop
    if re.match(r"\s*第?(?:[（(]|[一二三四五六七八九十\d]+[款项])",source[end:]):
        counts["unparsed_scope"] += 1
        return
    address = re.match(r"\s*"+LABEL,target["body_text"])
    if not address or article(address[0]) != article(target["label"]):
        counts["unverified_header"] += 1
        return
    desc = "同一文件版本中的明确条号" if rule=="internal" else "原文明写的文件名和条号"
    text = target["body_text"]
    lead = re.search("[。；：\\n]",text[address.end():])
    lead_end = min(len(text),address.end()+160,address.end()+lead.end() if lead else len(text))
    support = [proof(target,a,b,"被引项") for a,b in item_scopes(qualifier,text)]
    yield Link(origin["unit_id"],target["unit_id"],"REFERS_TO",rule,desc,
               (proof(origin,start,end,"引用原文"), proof(target,0,lead_end,"目标条文开头"),*support),
               qualifier=qualifier)


def direct(rows, titles, db, counts):
    labels = defaultdict(list)
    for uid,row in rows.items():
        labels[row["doc_version_id"],article(row["label"])].append(uid)
    for hint in db.execute("SELECT * FROM citation_hint ORDER BY origin,start"):
        row = rows.get(hint["origin"])
        if not row:
            continue
        if hint["reason"] != "pending":
            counts[hint["reason"]] += 1
            continue
        a,b = hint["start"],hint["stop"]
        sg.span(row["body_text"],a,b,hint["quote"])
        m = sg.CITE.fullmatch(hint["quote"])
        sg.ensure(m and m[1] == hint["target_label"], "Invalid citation pointer")
        uids = labels[row["doc_version_id"],article(m[1])]
        if uids != [hint["target"]]:
            counts["internal_unresolved"] += 1
            continue
        yield from reference(row,rows[uids[0]],a,b,"internal",counts)
    for row in rows.values():
        for m in TITLED.finditer(row["body_text"]):
            versions = titles.get(normalized(m["title"]),set())
            if len(versions)!=1:
                counts["title_missing_or_ambiguous"] += 1
                continue
            version, = versions
            uids = labels[version,article(m["label"])]
            if len(uids)!=1:
                counts["article_missing_or_ambiguous"] += 1
                continue
            target = rows[uids[0]]
            if m["code"] and clean.canonical(m["code"]).lower()!=clean.canonical(target["catalog_code"] or "").lower():
                counts["version_code_unconfirmed"] += 1
                continue
            yield from reference(row,target,*m.span(),"named" if version!=row["doc_version_id"] else "internal",counts)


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
