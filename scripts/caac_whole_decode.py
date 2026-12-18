"""Loss-aware decoding. Each retained field has a concrete source interval, never fuzzy text."""
from __future__ import annotations
import re
from collections import Counter

from caac_whole_inspect import load_items, rule_id
from caac_whole_tasks import sg, ctx, ensure, ROOT

DECODED = ROOT / "逐字段证据.json"
FIELDS = ("to", "docs", "time", "num", "alt")
NAMES = {"s", "cond", "cue", "exc", "acts", "link", "ref", "via", "m", "op", "join"}
VALUES = {"m": ("应", "禁", "可", "标准", "处罚", "未知"),
          "via": ("明示", "指代", "承接", "技术", "未知"),
          "join": ("单", "且", "或", "复合", "未知"),
          "op": ("单", "且", "或", "复合", "未知")}
END = re.compile(r"[。；;！？\n]|(?<!\d)\.(?!\d)")
BLOCK = re.compile(r"[。！？\n]|(?<!\d)\.(?!\d)")
SMALL = re.compile(END.pattern + r"|[，,]")


def contains(outer, inner):
    return bool(outer and inner and outer[0] <= inner[0] and inner[1] <= outer[1])


def overlaps(x, y):
    return bool(x and y and max(x[0], y[0]) < min(x[1], y[1]))


def around(t, place, boundary=END):
    a, b = 0, len(t)
    for m in boundary.finditer(t):
        if m.end() <= place[0]:
            a = m.end()
        if m.start() >= place[1]:
            b = m.start()
            break
    return [a, b, t[a:b]]


def pieces(t, q):
    if type(q) is not str or not q.strip() or len(q) > len(t):
        return []
    return [[m.start(), m.start()+len(q), q] for m in re.finditer("(?=" + re.escape(q) + ")", t)]


def raw_value(v):
    if type(v) is str:
        return v, None
    if type(v) is list and len(v) == 2 and type(v[0]) is str and type(v[1]) is int:
        return v[0], v[1]
    return "", None


def offending(out, field, code, raw=None):
    out["issues"].append(dict(field=field, code=code, raw=raw))


def vector(d, field, out, *, optional=True):
    v = d.get(field, [] if optional else None)
    if not isinstance(v, list) or len(v) > 80:
        offending(out, field, "not_list", v)
        return []
    return v


def locate(t, v, out, field, scopes=(), *, required=False):
    """A single compatible interval is required. A bad ordinal cannot be silently repaired."""
    if not required and (v is None or v == ""):
        return None
    q, n = raw_value(v)
    if not q.strip():
        offending(out, field, "bad_span", v)
        return None
    options = pieces(t, q)
    if not options:
        offending(out, field, "not_in_source", v)
        return None
    if n is not None:
        if n < 1 or n > len(options):
            offending(out, field, "bad_occurrence", v)
            return None
        return options[n - 1]
    if len(options) == 1:
        return options[0]
    for reason, scope in scopes:
        matches = [x for x in options if contains(scope, x)]
        if len(matches) == 1:
            out["traces"].append(dict(field=field, method=reason, selected=matches[0], scope=scope))
            return matches[0]
        if matches:
            options = matches
    offending(out, field, "ambiguous", v)
    return None


def windows(t, h, body=None):
    if not h:
        return []
    result = [("body", body)] if body else []
    result.extend([("clause", around(t, h, SMALL)), ("sentence", around(t, h)),
                   ("paragraph", around(t, h, BLOCK))])
    return result


def terms(t, src, field, out, scopes):
    answers = []
    for value in vector(src, field, out):
        q = locate(t, value, out, field, scopes, required=True)
        if q and q not in answers:
            answers.append(q)
    return answers


def action(t, src, key):
    out = dict(id=key, issues=[], traces=[], h=None, b=None, **{k: [] for k in FIELDS})
    if type(src) is not dict:
        offending(out, "acts", "not_object", src)
        return out
    if extra := sorted(set(src) - {"h", "b", *FIELDS}):
        offending(out, "acts", "unknown_keys", extra)
    out["b"] = b = locate(t, src.get("b"), out, "b", required=True)
    out["h"] = h = locate(t, src.get("h"), out, "h", [("body", b)] if b else [], required=True)
    if b and h and not contains(b, h):
        offending(out, "h", "head_outside_body", src.get("h"))
    if not b and h:
        # Keep h only for inspection. No invented contiguous body.
        offending(out, "b", "head_only", src.get("b"))
    for f in FIELDS:
        out[f] = terms(t, src, f, out, windows(t, h or b, b))
    return out


def relation(t, out, field, pair, anchor):
    if type(pair) is not list or len(pair) != 2:
        offending(out, field, "unpaired", pair)
        return None
    hint = windows(t, anchor)
    if field == "link":
        # An alias after 以下简称 is a scoped introduction, not an equivalence to every substring.
        term = raw_value(pair[0])[0]
        slots = [sg.span(t, m.start(2), m.end(2), m[2]) for m in ctx.DEF.finditer(t) if m[2] == term]
        if len(slots) == 1:
            hint.insert(0, ("introduced_alias", slots[0]))
    lhs = locate(t, pair[0], out, field + ".from", hint, required=True)
    if not lhs:
        return None
    if field == "link":
        # Only backwards links; overlapping titles cannot define themselves.
        hint = [("preceding", [0, lhs[0], t[:lhs[0]]])]
        clauses = list(END.finditer(t[:lhs[0]]))
        if clauses:
            a = clauses[-2].end() if len(clauses) > 1 else 0
            hint.insert(0, ("previous_sentence", [a, lhs[0], t[a:lhs[0]]]))
    else:
        hint = []
        close = around(t, lhs, SMALL)
        hint.append(("exception_scope", close))
        hint.extend(windows(t, lhs))
    rhs = locate(t, pair[1], out, field + ".to", hint, required=True)
    if not rhs:
        return None
    if (field == "link" and rhs[1] > lhs[0]) or (field == "exc" and overlaps(lhs, rhs)):
        offending(out, field, "scope_collision", pair)
        return None
    return [lhs, rhs]


def support(case, out, item):
    if type(item) is not list or len(item) != 3 or type(item[1]) is not str:
        offending(out, "ref", "malformed_context", item)
        return None
    v, key, w = item
    if key not in case["context"]:
        offending(out, "ref", "unknown_context", item)
        return None
    links = [r for r in case["links"] if r["ref"] == key and r["authority"] == "context_only"
             and r["status"] == "pending" and r["trigger"][2] == raw_value(v)[0]]
    if len(links) != 1:
        offending(out, "ref", "unlicensed_context", item)
        return None
    link, t = links[0], case["T"]["span"][2]
    lhs = locate(t, v, out, "ref.from", [("retrieval", link["trigger"])], required=True)
    rhs = locate(case["context"][key]["span"][2], w, out, "ref.to", required=True)
    if not lhs or not rhs:
        return None
    if (link["kind"] in ("citation", "previous_article") and lhs != link["trigger"]) or (
            link["evidence"] and not overlaps(link["evidence"], rhs)):
        offending(out, "ref", "unrelated_context_quote", item)
        return None
    return [lhs, key, rhs]


def decode_rule(c, sid, index, src):
    t = c["T"]["span"][2]
    out = dict(id=rule_id(sid, index, src), index=index, issues=[], traces=[], acts=[],
               s=[], cond=[], link=[], ref=[], exc=[], cue=None, **{k: "未知" for k in VALUES})
    if not isinstance(src, dict):
        offending(out, "rules", "not_object", src)
        return out
    if extra := sorted(set(src) - NAMES):
        offending(out, "rules", "unknown_keys", extra)
    for k, allowed in VALUES.items():
        if src.get(k) not in allowed:
            offending(out, k, "missing_or_unknown_enum", src.get(k))
        else:
            out[k] = src[k]
    for i, item in enumerate(vector(src, "acts", out, optional=False)):
        out["acts"].append(action(t, item, f'{out["id"]}/{i+1}'))
    if not out["acts"]:
        offending(out, "acts", "empty_rule")
    anchor = next((a["h"] or a["b"] for a in out["acts"] if a["h"] or a["b"]), None)
    scopes = windows(t, anchor)
    for k in ("s", "cond"):
        out[k] = terms(t, src, k, out, scopes)
    out["cue"] = locate(t, src.get("cue"), out, "cue", scopes)
    for f in ("link", "exc"):
        for pair in vector(src, f, out):
            val = relation(t, out, f, pair, anchor)
            if val:
                out[f].append(val)
    for triplet in vector(src, "ref", out):
        val = support(c, out, triplet)
        if val:
            out["ref"].append(val)
    return out


def decode(c, sid, entry):
    try:
        rules = load_items(entry, "rules")
    except sg.Invalid as exc:
        return dict(request_id=entry["id"], issues=[str(exc)], rules=[])
    return dict(request_id=entry["id"], issues=[],
                rules=[decode_rule(c, sid, i, src) for i, src in enumerate(rules)])


def build(cases, raw):
    runs = {}
    for channel, replies in raw["replies"].items():
        runs[channel] = {}
        for sid, record in replies.items():
            c = cases[sid]
            # Target-only channel cannot link even to a guessed context id.
            if channel == "alone":
                c = dict(c, context={}, links=[])
            runs[channel][sid] = decode(c, sid, record)
    return dict(context=sg.digest(sg.pack(cases)), raw=sg.digest(sg.pack(raw)), runs=runs)


def stats(data):
    for channel, values in data["runs"].items():
        rules = [r for c in values.values() for r in c["rules"]]
        acts = [a for r in rules for a in r["acts"]]
        issues = Counter((e["code"], e["field"]) for r in rules+acts for e in r["issues"])
        print(channel, len(rules), len(acts), "head", sum(a["h"] is not None for a in acts),
              "body", sum(a["b"] is not None for a in acts), "links", sum(len(r["link"]) for r in rules),
              "refs", sum(len(r["ref"]) for r in rules), issues.most_common(12))


if __name__ == "__main__":
    from caac_whole_tasks import inputs, RAW
    draft = build(inputs(), ctx.read(RAW))
    stats(draft)
    sg.save(DECODED, draft)
