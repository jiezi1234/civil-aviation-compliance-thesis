"""Expanded retrieval scope built from the exact cross-clause development allowlist."""
from contextlib import closing
from hashlib import sha256
import re

import caac_source_graph as sg
from .corpus import Corpus, MODEL, WIDTH, WORK

RETRIEVAL_ROOT = WORK.parent / "qa-development-v1"
# The initial index used the then-current graph digest as a namespace. Keep
# that format for compatibility. Content is still hashed piece by piece below.
# DialogueSources separately binds each session to the active graph release.
INDEX_NAMESPACE = "861c97d110e9bd631b1936e91a9f7cd14476e2e46578bc739abf2277adf1a0dc"


def read_pieces(db, rows):
    """Verify every original quote and the complete, ordered coverage of every clause."""
    pieces, ends = {}, {}
    for part in db.execute("SELECT * FROM piece ORDER BY parent_id,evidence_start"):
        uid = part["parent_id"]
        if uid not in rows:
            continue
        row = rows[uid]
        h, a, b = (part[k] for k in ("context_end", "evidence_start", "evidence_end"))
        key, body = part["chunk_id"], row["body_text"]
        last = ends.get(uid, 0)
        sg.ensure(0 <= h <= a < b <= len(body) and last <= a and not body[max(h, last):a].strip(),
                  "Gaps or overlapping evidence in " + key)
        quote = body[a:b]
        sg.ensure(sg.digest(quote) == part["quote_sha256"] and key not in pieces, "Invalid piece " + key)
        text = f"{row['title']} {row['label']} {body[:h]}{quote}"
        sg.ensure(0 < len(text) <= 1500, "Embedding length out of range")
        pieces[key] = dict(unit_id=uid, text=text, start=a, end=b, body_sha256=row["body_sha256"],
                           file_sha256=row["file_sha256"], doc_version_id=row["doc_version_id"])
        ends[uid] = b
    sg.ensure(rows and ends.keys() == rows.keys(), "Missing development clause")
    for uid, end in ends.items():
        row = rows[uid]
        sg.ensure(not row["body_text"][end:].strip() and sg.digest(row["body_text"]) == row["body_sha256"],
                  "Incomplete or changed development source")
    return pieces


class DevelopmentCorpus(Corpus):
    """Retain the original pilot and graph projection without enlarging the graph's claims."""
    def __init__(self):
        from .cross_route import active_catalog
        catalog = active_catalog()
        self.pilot = Corpus()
        self.plan, self.samples, self.records = self.pilot.plan, self.pilot.samples, self.pilot.records
        self.rows = catalog.rows
        self.addresses = catalog.titles
        self.titles = {title for title, _ in self.addresses}
        with closing(sg.readonly()) as db:
            self.pieces = read_pieces(db, self.rows)
        sg.ensure(all(self.pieces.get(k) == p for k, p in self.pilot.pieces.items()), "Pilot mismatch")
        signature = sha256(sg.pack(["development-retrieval-v1", self.pilot.release, INDEX_NAMESPACE,
                                    MODEL, WIDTH]).encode())
        for key in sorted(self.pieces):
            signature.update(sg.pack([key, self.pieces[key]]).encode())
        self.release = signature.hexdigest()

    def match_address(self, question):
        """Apply explicit document/number constraints before either retrieval channel truncates."""
        from .cross_index import article, LABEL
        from .clarification import NAMES, editions, marked_address
        query = marked_address(question,self)
        titles = NAMES.findall(query)
        labels = re.findall(LABEL, query)
        if not titles and not labels:
            return [], None
        if len(titles) > 1 or len(labels) > 1:
            return [], "clarify"
        title = titles[0] if titles else None
        number = article(labels[0]) if labels else None
        if title and number and title in self.titles:
            uids = list(self.addresses.get((title, number), []))
        else:
            uids = [u for (name, label), keys in self.addresses.items()
                    if (not number or number == label) and
                    (not title or (name == title if title in self.titles else title in name))
                    for u in keys]
        if not uids:
            return [], "empty"
        # A number missing from one edition must not silently select a different year.
        if (number and len(uids)>1) or len(editions(title,self))>1:
            return [], "clarify"
        return uids, None
