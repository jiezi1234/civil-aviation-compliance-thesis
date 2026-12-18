"""Rebuild bounded source packets. Only target T can introduce an operative event."""
import json
import re
import unicodedata
from collections import defaultdict
from contextlib import closing

import caac_evidence_gate as gate
import caac_fourth_panel as fourth
import caac_open_extract as ox
import caac_whole_panel as panel
from caac_whole_panel import sg, ensure, ROOT, DOC

Q_SHA = "df0ac9cff26393ed355060c55eb0ee30ad656b29bb67e9324491eadf97a3df61"
U_SHA = "5701ef7ea31e341b7321c44160c891310f8c032c99c39d4dbb9ff1f3060c4aa4"
CONTEXT = ROOT / "上下文证据.json"
DEF = re.compile(r'(所称(?:的)?|以下简称)[“「]?([\u4e00-\u9fffA-Za-z0-9]{2,18}?)(?=[”）),，。:：、]|是指)')
REL = re.compile(r'前一条|上一条|前条|前款|上款|前项|上述|前述|本章上述|本条第[一二三四五六七八九十\d]+[项款]')
PRON = re.compile(r'其(?!他|它|中|余)|该(?!等)[\u4e00-\u9fff]{1,8}?(?=可以|应当|必须|的|中|，|。)')
ANON = re.compile(r"^(?:第[^\s条]{1,15}\s*条)?\s*(?:(?:对于|当|如|在|对)[^。；]{1,55}[，,])?\s*"
                  r"(?:应当|必须|不得|禁止|可以)")
HINT = re.compile(r'([^，,。；;：:\n]{1,55}(?:应当|必须|不得|可以|由)[^。；;：:\n]{0,40}[：:])\s*(?=[(（])')
MAX_CTX, MAX_CHARS = 4, 1150


def read(p):
    return json.loads(p.read_bytes())


def freeze(path, obj):
    if path.exists():
        ensure(read(path) == obj, "Frozen artifact changed: " + path.name)
    else:
        sg.save(path, obj)


def targets():
    ensure(sg.file_sha(fourth.PANEL) == Q_SHA and sg.file_sha(panel.PANEL) == U_SHA, "Changed sample")
    rows = {}
    for x in read(fourth.PANEL)["samples"]:
        t, = x["job"]["targets"]
        rows[x["sample_id"]] = {k: t[k] for k in ("unit_id", "body_sha256", "doc_version_id")}
        rows[x["sample_id"]]["file_sha256"] = x["file_sha256"]
    for x in read(panel.PANEL)["entries"]:
        rows[x["id"]] = {k: x[k] for k in ("unit_id", "body_sha256", "doc_version_id", "file_sha256")}
    ensure(len(rows) == 29 == len({r["unit_id"] for r in rows.values()}), "Incomplete or repeated targets")
    return dict(sorted(rows.items()))


def span(t, m, k=0):
    return sg.span(t, m.start(k), m.end(k), m[k])


def number(label):
    """Consecutive simple article numbers only. Dotted CCAR series may skip numbers."""
    label = unicodedata.normalize("NFKC", label)
    m = re.fullmatch(r"第(\d+|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])条", label)
    if not m:
        return None
    s = m[1]
    if s.isdecimal():
        return int(s)
    digits = "〇一二三四五六七八九"
    if "十" in s:
        a, b = s.split("十")
        return (digits.index(a) if a else 1) * 10 + (digits.index(b) if b else 0)
    return digits.index(s)


def previous(row, other):
    if not other or not row["heading_path"] or row["heading_path"] != other["heading_path"]:
        return False
    a, b = number(row["label"]), number(other["label"])
    if not a or not b or b + 1 != a or row["doc_version_id"] != other["doc_version_id"]:
        return False
    seq = [re.search(r":U(\d+)$", r["unit_id"]) for r in (row, other)]
    return all(seq) and int(seq[0][1]) == int(seq[1][1]) + 1


def origins(db, row):
    """Retrieve exact links, narrowly scoped definition candidates, then optional neighbours."""
    t, uid, ver = row["body_text"], row["unit_id"], row["doc_version_id"]
    rows = {x["unit_id"]: dict(x) for x in db.execute(
        "SELECT * FROM clause WHERE doc_version_id=? ORDER BY unit_id", (ver,))}
    labels = {x["label"]: k for k, x in rows.items()}
    for _, a, b, quote, _, target, reason in sg.citations(t, uid, labels):
        yield "citation", sg.span(t, a, b, quote), target, None, reason
    explicit = list(REL.finditer(t))
    prior = max((p for p in rows if p < uid), default=None)
    adjacent = prior if previous(row, rows.get(prior)) else None
    for m in explicit:
        if m[0] in ("前一条", "上一条", "前条"):
            yield "previous_article", span(t, m), adjacent, None, "pending" if adjacent else "unresolved"
        else:
            yield "internal_or_broad", span(t, m), None, None, "inspect_scope"
    definitions = defaultdict(list)
    for key, x in rows.items():
        if key == uid:
            continue
        txt = x["body_text"]
        for m in DEF.finditer(txt):
            if m[2] in t:
                definitions[m[2]].append((key, span(txt, m), "alias" if m[1] == "以下简称" else "definition"))
    for term in sorted(definitions, key=lambda x: (-len(x), t.index(x), x)):
        matches = definitions[term]
        a = t.index(term)
        marker = sg.span(t, a, a + len(term), term)
        if len(matches) > 1:
            yield "definition", marker, None, None, "multiple_definitions"
        else:
            target, quote, kind = matches[0]
            yield kind, marker, target, quote, "pending"
    m = ANON.search(t)
    if m or any("上述" in z[0] for z in explicit):
        hint = span(t, m) if m else span(t, next(z for z in explicit if "上述" in z[0]))
        yield "neighbour", hint, adjacent, None, "lead_only" if adjacent else "unresolved"


def local_clues(text):
    out = []
    for category, pattern in (("pronoun", PRON), ("list_header", HINT), ("definition", DEF)):
        for match in pattern.finditer(text):
            out.append(dict(kind=category, quote=span(text, match)))
    return sorted(out, key=lambda r: r["quote"][0])


def case(db, row):
    t = row["body_text"]
    refs, links, seen, used = {}, [], {}, 0
    for kind, trigger, uid, target_span, status in origins(db, row):
        key = None
        if uid:
            source = sg.get_clause(db, uid)
            ensure(uid != row["unit_id"] and all(row[k] == source[k] for k in
                   ("doc_version_id", "file_sha256", "source_id")), "Cross-version linkage")
            body = source["body_text"]
            if target_span:
                sg.span(body, *target_span)
            if uid not in seen and (len(refs) >= MAX_CTX or used + len(body) > MAX_CHARS):
                status = "outside_window"
            else:
                if uid not in seen:
                    seen[uid] = f"X{len(seen)+1}"
                    used += len(body)
                    refs[seen[uid]] = sg.cite(source)
                key = seen[uid]
        links.append(dict(kind=kind, trigger=trigger, ref=key, evidence=target_span if key else None,
                          status=status, authority="lead_only" if kind == "neighbour" else "context_only"))
    return dict(T=sg.cite(row), context=refs, links=links, clues=local_clues(t),
                groups=list(ox.lists(t)), status="draft_only")


def build():
    cases = {}
    with closing(sg.readonly()) as db:
        ensure(sg.logical_sha(db) == gate.SOURCE_SHA, "Source graph changed")
        for sid, ref in targets().items():
            row = sg.get_clause(db, ref["unit_id"])
            ensure(all(row[k] == v for k, v in ref.items()), "Target mismatch")
            cases[sid] = case(db, row)
    return dict(version=1, q_sha=Q_SHA, u_sha=U_SHA, source_sha=gate.SOURCE_SHA, cases=cases)


def material(c, use_context=True):
    # No old candidate, answer, evaluation, label, neighbouring opinion or model output.
    out = {"标题": c["T"]["title"], "T": c["T"]["span"][2]}
    if use_context:
        out["X"] = {k: r["span"][2] for k, r in c["context"].items()}
        out["检索线索"] = [[x["trigger"][2], x["ref"], x["kind"]] for x in c["links"] if x["ref"]]
    return out


def paired(cases, limit=8):
    # Prioritize direct citations and implicit subject contrast, before definition-only contexts.
    def priority(sid):
        kinds = {r["kind"] for r in cases[sid]["links"] if r["ref"]}
        return (0 if {"citation", "previous_article"} & kinds else 1 if "neighbour" in kinds else 2,
                sg.digest("38-paired-" + sid))
    return sorted((k for k, c in cases.items() if c["context"]), key=priority)[:limit]


if __name__ == "__main__":
    data = build()
    freeze(CONTEXT, data)
    print(sg.file_sha(CONTEXT), len(data["cases"]), paired(data["cases"]))
