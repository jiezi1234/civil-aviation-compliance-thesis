"""Connect three views by article position. Preserve alternatives and argument scope on merge."""
from collections import defaultdict
import re
import caac_rule_graph as graph
import caac_rule_logic as logic
import caac_whole_decode as dec
from caac_whole_tasks import ctx, ensure, sg

PREVIOUS = "29bdbd49b79cc955916f8432386995a9917db224382cf8ee94371a5db197aa76"
ROLES = {"s": "actors", "cond": "conditions", "to": "recipients", "time": "times",
         "docs": "materials", "exc": "exceptions"}
PENALTY = re.compile(r"责令|没收|给予警告|警告|吊销|撤销|不予受理|不予许可|(?:并)?处以|处(?=\d|\s|[一二三四五六七八九十])")
SPLIT = re.compile(r"或者|或是|以及|、|并且")
MODE = {"must": "应", "must_not": "禁", "may": "可"}
KEYS = ("unit_id", "doc_version_id", "body_sha256", "file_sha256")


def source(c):
    return {k: c["T"][k] for k in KEYS}


def previous(cases):
    ensure(sg.file_sha(graph.GRAPH) == PREVIOUS, "Prior rule graph changed")
    p = ctx.read(graph.GRAPH)
    out = {sid: [] for sid in cases}
    for rid, row in p["rules"].items():
        sid = row["sid"]
        ensure(rid == row["id"] and sid in cases and all(row["source"][k] == v for k, v in
               source(cases[sid]).items()), "Unpaired baseline")
        out[sid].append(row)
    return {s: sorted(v, key=lambda r: (r["event"]["focus"], r["id"])) for s, v in out.items()}


def unique(spans):
    return [list(x) for x in sorted({tuple(v) for v in spans if v})]


def canon(t, h, body):
    """Keep a literal main predicate. Retain modal and scope separately in the source proposal."""
    a, b, q = h
    if q == "进行" and body and dec.contains(body, h):
        m = re.match(r"[\u4e00-\u9fff]{1,5}?(?:处理|检查|核验|评估|登记)(?=$|[、，。；])", t[b:body[1]])
        if m and not re.search(r"^(?:对|向|由|了|在)", m[0]):
            return sg.span(t, b, b+m.end(), m[0])
    if q == "检查" and t[max(0, a-2):a] == "巡视":
        return sg.span(t, a-2, b, t[a-2:b])
    if q == "落实" and t[max(0, a-2):a] == "协调":
        return sg.span(t, a-2, b, t[a-2:b])
    if m := re.fullmatch(r"(?:应当|不得|可以|必须|不准|禁止|并|给予|自动)(?:再次)?(.{2,})", q):
        a += m.start(1)
        q = m[1]
    if m := re.fullmatch(r"(责令).{1,8}|(撤销)(?:许可|资格|执照)|(申请)(?:变更|换发|延续)(?:.{0,8})", q):
        b = a + len(next(x for x in m.groups() if x))
    return sg.span(t, a, b, t[a:b])


def heads(t, act):
    h, b = act["h"], act["b"]
    if not h:
        if b and (m := re.search(r"处以(?=.{1,26}罚款)", b[2])):
            return [(sg.span(t, b[0]+m.start(), b[0]+m.end(), m[0]), "penalty_from_body")]
        return []
    if SPLIT.search(h[2]):
        # Never split bare noun lists or composites with a long dependent item.
        parts = SPLIT.split(h[2])
        if 2 <= len(parts) <= 8 and all(re.fullmatch(r"[\u4e00-\u9fff]{2,4}", s) for s in parts):
            spans, pos = [], 0
            for part in parts:
                i = h[2].index(part, pos)
                pos = i + len(part)
                spans.append((sg.span(t, h[0]+i, h[0]+pos, part), "within_group"))
            return spans
    loc = canon(t, h, b)
    return [(loc, "literal" if loc == h else "predicate_boundary")]


def structural(c, rule, h):
    t = c["T"]["span"][2]
    if any(dec.contains(p, h) for p in rule["cond"]) and rule["m"] == "处罚":
        return "trigger_instead_of_consequence"
    end = dec.around(t, h)[1]
    tail = t[h[1]:end]
    if c["groups"] and h[2] in {"遵守", "做好", "履行", "执行"} and re.match(
            r"(?:以下|下列|如下).{0,26}[：:]", tail):
        return "list_heading"
    if c["groups"] and h[2] in {"有", "属于"} and any(dec.contains(m, h) for g in c["groups"] for m in g["members"]):
        return "requirement_member"
    if re.search(r"起.{1,7}(?:日|天|月|年)内$", h[2]) and c["groups"]:
        return "time_member"
    return None


def folded(t, h, c, linked):
    # Several generated rows may point at a single action under a numbered ANY group.
    groups = [g for g in c["groups"] if not g["issues"] and h[1] <= g["members"][0][0]
              and g["logic_hint"] in ("any", "all") and logic.numbered_boundaries(t, g["members"])]
    if len(groups) != 1:
        return None
    g = groups[0]
    root = t[:g["members"][0][0]]
    matches = list((logic.ANY if g["logic_hint"] == "any" else logic.ALL).finditer(root))
    if len(matches) != 1 or matches[0].end() > h[0] or re.search(r"[。；;\n]", t[matches[0].end():h[0]]):
        return None
    cue = ctx.span(t, matches[0])
    if re.search(r"(?:非|不|没有|除)$", t[max(0, cue[0]-2):cue[0]]):
        return None
    described = [m for m in g["members"] if any(dec.overlaps(q, m) for r, _, _ in linked for q in r["cond"])]
    outer = unique(v for r, _, _ in linked for v in r["cond"] if v[1] <= cue[0])
    return dict(op=g["logic_hint"], members=g["members"], cue=cue, outer=outer,
                covered_members=len(described), provenance="numbering_and_intro")


def align(c, primary, prior):
    """One action occurrence is one candidate. Do not collapse repeated words at different offsets."""
    t = c["T"]["span"][2]
    merged = defaultdict(lambda: {"current": [], "prior": []})
    retained = []
    for r in primary["rules"]:
        for a in r["acts"]:
            terms = heads(t, a)
            if not terms:
                retained.append(dict(type="unanchored_action", act=a["id"], occurrence=a["b"]))
                continue
            for h, reason in terms:
                why = structural(c, r, h)
                if why:
                    retained.append(dict(type=why, act=a["id"], occurrence=h))
                else:
                    merged[tuple(h)]["current"].append((r, a, reason))
    for item in prior:
        e = item["event"]
        p = item["canonical"].get("focus") or e["focus"]
        p = canon(t, sg.span(t, *p), None)
        if p[2] == "进行":
            alts = [q for q in merged if q[0] == p[1] and q[2].endswith(("检查", "处理", "核验", "评估", "登记"))]
            if len(alts) == 1:
                p = list(alts[0])
        merged[tuple(p)]["prior"].append(item)
    results = []
    for p, grouped in sorted(merged.items()):
        h = list(p)
        linked = grouped["current"]
        group = folded(t, h, c, linked)
        # Valid alternatives stay attached to the enclosing condition group. Never flatten
        # two unrelated conditional branches for the same head into a conjunction.
        flavors = {sg.pack([r["s"], r["m"], r["cond"], r["join"], r["exc"], a["time"], a["to"], a["docs"]])
                   for r, a, _ in linked}
        can_fold = bool(group and len({sg.pack([r["s"], r["m"]]) for r, _, _ in linked}) == 1 and
                        group["covered_members"] == len(group["members"]))
        conflicts = len(flavors) > 1 and not can_fold
        results.append(dict(focus=h, group=group, variant_conflict=conflicts, **grouped))
    return results, retained


def match(candidate, blind):
    h = candidate["focus"]
    exact, overlap = [], []
    for r in blind["rules"]:
        for a in r["acts"]:
            if a["h"] == h:
                exact.append((r, a))
            elif dec.overlaps(a["h"], h):
                overlap.append((r, a))
    return exact or overlap


def comparison(event, matches):
    # Absence from a blind read is neither disproof nor confirmation.
    if not matches:
        return {"status": "no_match", "ids": [], "fields": {}}
    result = {}
    for f, long_name in ROLES.items():
        values = unique([term for r, a in matches for term in
                         ([v[0] for v in r["exc"]] if f == "exc" else r[f] if f in r else a[f])])
        left = event[long_name]
        if left == values:
            status = "same" if values else "neither"
        elif not left:
            status = "blind_only"
        elif not values:
            status = "draft_only"
        elif all(any(dec.overlaps(x, p) for p in values) for x in left) and all(
                any(dec.overlaps(x, p) for p in left) for x in values):
            status = "boundary"
        else:
            status = "different"
        result[long_name] = dict(status=status, blind=values)
    modes = sorted({r["m"] for r, _ in matches})
    return dict(status="aligned" if len(matches) == 1 else "multiple", ids=[a["id"] for _, a in matches],
                fields=result, modes=modes, modal_match=modes == [event["mode"]])


def as_raw(primary):
    """Original six-role metric. Unlocatable predicates count as FP rather than disappearing."""
    result = []
    for r in primary["rules"]:
        for a in r["acts"]:
            e = dict(kind="后果" if r["m"] == "处罚" else "要求",
                     focus=a["h"] or [-1, -1, "unanchored:" + a["id"]])
            for f, role in ROLES.items():
                e[role] = [x[0] for x in r["exc"]] if f == "exc" else r[f] if f in r else a[f]
            result.append(e)
    return result
