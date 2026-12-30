"""A publication directory over the *admitted* clause rows, independent of retrieval rank."""

from collections import defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
import unicodedata

import caac_source_graph as sg

from . import clarification as cl, docnames as names
from .cross_index import LABEL, article


CATALOG = "8b787d1e643e370e1ab924cb03fc17da308e22a46490ec334e7ff8d557a771fc"
COUNTRY = "中华人民共和国"
ALIASES = {COUNTRY + "民用航空法": ("民航法",)}


def listed_dates(rows):
    """The catalog adds dates only. It can never add a title, document, or unit to the index."""
    admitted = {r["source_id"]: r for r in rows.values() if r.get("source_id") and r.get("publication_url")}
    dates = {}
    if not admitted:
        return dates
    try:
        raw = (sg.RAW / "catalog.jsonl").read_bytes()
    except OSError:
        return dates
    if sha256(raw).hexdigest() != CATALOG:
        return dates
    for line in raw.splitlines():
        item = json.loads(line)
        key = item["source_id"]
        if key in admitted and all(
            admitted[key].get(k) == item.get(k) for k in ("title", "catalog_code", "publication_url")
        ):
            dates[key] = item.get("listed_date") or ""
    return dates


def metadata(source, title, code, listed):
    year = cl.EDITION.search(title)
    day = cl.CATALOG_DATE.search(title)
    return dict(
        source=source,
        title=title,
        code=code,
        listed=listed,
        year=year[1] if year else listed[:4],
        effective=names.day_key(day[1]) if day else "",
    )


def aliases(title):
    stem = cl.EDITION.sub("", title)
    return {title, title.removeprefix(COUNTRY), stem, stem.removeprefix(COUNTRY), *ALIASES.get(stem, ())}


def same_text(row):
    # Compatibility folding would erase distinctions between exponents and ordinary digits.
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", row["body_text"]))


@dataclass
class Publication:
    meta: dict
    labels: dict = field(default_factory=lambda: defaultdict(list))
    unique: list = field(default_factory=list)
    conflicts: set = field(default_factory=set)

    def option(self):
        m = self.meta
        if cl.EDITION.search(m["title"]):
            return "《" + m["title"] + "》"
        parts = [m["code"] or "《" + m["title"] + "》"]
        if m["listed"]:
            parts.append("目录日期 " + m["listed"])
        return " · ".join(parts)


@dataclass
class Match:
    uids: list = field(default_factory=list)
    state: str | None = None
    pending: dict | None = None
    variants: tuple = ()


def ask(slot, question, options=(), **data):
    return Match(state="clarify", pending=cl.prompt(slot, question, options) | data)


class Directory:
    def __init__(self, base):
        self.titles = defaultdict(list)
        self.codes = defaultdict(list)
        self.labels = defaultdict(list)
        self.units = {}
        rows = getattr(base, "rows", None)
        if rows is None:
            # A title/number-only catalog has no authority to merge duplicate records.
            rows = {
                uid: dict(title=title, label=label, source_id=uid if len(ids) > 1 else title)
                for (title, label), ids in base.addresses.items()
                for uid in ids
            }
        dates = listed_dates(rows)
        pubs = {}
        for uid, row in rows.items():
            title = names.fold(row["title"])
            source = row.get("source_id") or title
            code = names.fold(row.get("catalog_code") or "").upper()
            listed = dates.get(source, "")
            # Several files may carry one publication. A second publication page is only
            # a possible duplicate when title, code and catalog date are all established.
            key = (title, code, listed or source) if code else (title, code, source)
            if key not in pubs:
                pub = pubs[key] = Publication(metadata(source, title, code, listed))
                for name in aliases(title):
                    self.titles[name].append(pub)
                if code:
                    self.codes[code].append(pub)
            pub = pubs[key]
            label = article(row["label"])
            pub.labels[label].append(uid)
            self.units[uid] = pub
        self.names = sorted(self.titles, key=len, reverse=True)
        self.publications = list(pubs.values())
        for pub in self.publications:
            for label, ids in pub.labels.items():
                self.labels[label].append(pub)
                ids.sort()
                if len(ids) > 1 and len({same_text(rows[u]) for u in ids}) > 1:
                    pub.conflicts.add(label)
                else:
                    pub.unique.append(ids[0])

    def information(self, uid, label):
        pub = self.units.get(uid)
        if not pub:
            return {}
        number = article(label)
        return dict(
            code=pub.meta["code"],
            listed=pub.meta["listed"],
            amendment="关于修改《" in pub.meta["title"] and pub.meta["title"].endswith("的决定"),
            copies=len(pub.labels[number]),
            conflict=number in pub.conflicts,
        )

    def citation_check(self, uids, question):
        """A selector picking one hit cannot settle an unstated version for the user."""
        families = {cl.EDITION.sub("", self.units[u].meta["title"]) for u in uids if u in self.units}
        ambiguous = [name for name in families if len(self.titles[name]) > 1]
        if not ambiguous:
            return None
        if cl.CURRENT.search(question):
            return Match(state="unverified_version")
        if len(ambiguous) > 1:
            return Match(state="multiple_addresses")
        return self.locate("《" + ambiguous[0] + "》")

    def related(self, title):
        other = sorted(
            {p.meta["title"] for p in self.publications if "修改《" + title + "》的决定" in p.meta["title"]}
        )
        if not other:
            return Match(state="empty")
        return ask(
            "document",
            f"未定位到《{title}》的独立正文。库里有相关修改决定，"
            "条号可能不同。要核对修改决定，还是补充另一份文件名？",
            ["《" + s + "》" for s in other],
        )

    def locate(self, question, publication=None):
        text = names.marked(question, self.names)
        titles = cl.NAMES.findall(text)
        labels = re.findall(LABEL, cl.NAMES.sub("", text))
        codes, revisions, dates = names.selectors(text)
        if not (titles or codes or labels):
            return Match(state="empty" if publication else None)
        if any(len(set(values)) > 1 for values in (titles, labels, codes, revisions, dates)):
            return Match(state="multiple_addresses")
        if names.negated_selector(text):
            return Match(state="multiple_addresses")
        if cl.CURRENT.search(text):
            return Match(state="unverified_version")
        title = titles[0] if titles else ""
        label = article(labels[0]) if labels else ""
        if not title and not codes:
            numbered = self.labels.get(label, [])
            if not numbered:
                return Match(state="empty")
            if len(numbered) > 1 or dates or revisions:
                options = sorted({"《" + cl.EDITION.sub("", p.meta["title"]) + "》" for p in numbered})
                return ask(
                    "document",
                    f"要查哪份文件的{labels[0]}？请回复文件全名或文号。",
                    options if len(options) <= 3 else [],
                )
            pubs = numbered
        elif title:
            pubs = self.titles.get(title, [])
            if not pubs and (suffix := cl.EDITION.search(title)) and names.EDITION.fullmatch(suffix[0][1:-1]):
                pubs = self.titles.get(cl.EDITION.sub("", title), [])
                inside = names.selectors(suffix[0][1:-1])[2]
                if not inside:
                    return Match(state="empty")
                dates += inside
            if not pubs:
                return self.related(title) if not codes else Match(state="empty")
        else:
            pubs = self.codes.get(codes[0], [])
            if not pubs:
                return Match(state="empty")
        constraints = [("code", c) for c in codes] + [("revision", r) for r in revisions] + dates
        if publication:
            constraints.append(("source", publication))
        for kind, value in constraints:
            hits = [p for p in pubs if names.matches(p.meta, kind, value)]
            if not hits:
                contradiction = (
                    (title and kind == "code" and value in self.codes)
                    or kind == "source"
                    or (kind in ("year", "day", "effective") and (codes or revisions))
                )
                return Match(state="conflicting_identity" if contradiction else "empty")
            pubs = hits
        if len(pubs) > 1:
            ordered = sorted(
                pubs, key=lambda p: (p.meta["year"], p.meta["listed"], p.meta["code"], p.meta["title"])
            )
            options = [p.option() for p in ordered]
            if len(set(options)) != len(options):
                return Match(state="indistinguishable_sources")
            item = "的" + labels[0] if labels else ""
            return ask(
                "version",
                f"《{cl.EDITION.sub('', title)}》有多个版本。你要核对哪个版本{item}？"
                "可选下方版本，或回复年份、文号。目录日期不代表现行效力。",
                options,
                publications=[dict(p.meta) for p in ordered],
            )
        pub = pubs[0]
        if label in pub.conflicts:
            return Match(state="conflicting_sources", variants=tuple(pub.labels[label]))
        result = pub.labels.get(label, [])[:1] if label else pub.unique
        return Match(list(result)) if result else Match(state="empty")


def variants(base, uids):
    """Frozen source pointers only. Discrepant text never becomes a citable answer."""
    links = []
    for uid in uids:
        row = base.rows[uid]
        url = row.get("url", "")
        if not re.fullmatch(r"https://(?:[a-z0-9-]+\.)*caac\.gov\.cn/[^\s]+", url, re.I):
            continue
        links.append(
            dict(
                title=row["title"],
                label=row["label"],
                code=row.get("catalog_code") or "",
                page_start=row.get("page_start"),
                page_end=row.get("page_end"),
                url=url,
            )
        )
    return links


def directory(base):
    return getattr(base, "directory", None) or Directory(base)
