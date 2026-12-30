"""Render a portable audit view with no network requests or session data."""

from pathlib import Path
from urllib.parse import urlsplit

from .field_metrics import LABELS, passed
from .field_protocol import ARMS
from .field_score import EVENTS, SUPPORT
from .protocol import check, norm, pack


def intervals(text, anchors):
    """Map normalized witness text back to unmodified source offsets."""
    flat = []
    positions = []
    for i, ch in enumerate(text):
        for c in norm(ch):
            flat.append(c)
            positions.append(i)
    haystack = "".join(flat)
    result = []
    for word in anchors:
        start = haystack.find(norm(word))
        if start >= 0:
            result.append([positions[start], positions[start + len(norm(word)) - 1] + 1])
    return result


def reply(t, j, review):
    citations = [
        dict(id=c["unit_id"], ref=c["ref"], a=c["start"], b=c["end"], focus=c["focus"])
        for c in t["citations"]
    ]
    tools = [
        dict(name=q["tool"], state=q.get("status"), count=q.get("count"))
        for q in t["runtime"].get("tools", [])
    ]
    return dict(
        text=t["answer"],
        ok=j["passed"],
        event=j["event"],
        note=review["note"],
        faith=SUPPORT[j["support"]],
        state=t["status"],
        decision=t["decision"]["reason"],
        read=j["read"],
        cited=j["cited"],
        integrity=j["integrity"],
        same=j["unchanged"],
        ref_count=t.get("context", {}).get("refs"),
        route=t.get("action", ""),
        rank={k: v["ranks"] if v else [] for k, v in j["ranks"].items()},
        ms=t["ms"],
        candidate=bool(t.get("candidate_only") or j["technical"]),
        citations=citations,
        options=(t.get("clarification") or {}).get("options", []),
        tools=tools,
        paths=[[dict(src=q["src"], dst=q["dst"], relation=q["relation"]) for q in p] for p in t["paths"]],
    )


def bundle(plan, runs, scores, reviews, rows, stats):
    articles = {}
    for u, r in rows.items():
        url = urlsplit(r["url"] or "")
        check(
            url.scheme in ("http", "https") and url.netloc and not url.username and not url.password,
            "Invalid URL",
        )
        articles[u] = dict(
            title=r["title"],
            label=r["label"],
            text=r["body_text"],
            code=r["catalog_code"],
            url=r["url"],
            page=r["page_start"],
            end=r["page_end"],
        )
    items = {}
    for k, ts in plan.items():
        if not all(k in runs[a] for a in ARMS):
            continue
        data = []
        for n, e in enumerate(ts):
            sources = [
                dict(
                    id=g["unit"],
                    options=g["accepted"],
                    marks=intervals(rows[g["unit"]]["body_text"], g["anchors"]),
                )
                for g in e["goal"]
            ]
            entry = dict(
                message=e["message"],
                want=e["want"],
                kind=e["kind"],
                sources=sources,
                options=e.get("options", []),
            )
            for arm in ARMS:
                j = scores[arm][k][n]
                entry[arm] = reply(runs[arm][k][n], j, reviews[j["card"]])
            data.append(entry)
        items[k] = dict(key=k, group=k[0], turns=data, **{a: passed(scores[a][k]) for a in ARMS})
    return dict(items=items, articles=articles, events=EVENTS, groups=LABELS, stats=stats)


def render(*args):
    base = Path(__file__).parent
    css = (base / "review.html").read_text("utf8").split("<style>", 1)[1].split("</style>", 1)[0]
    page = (base / "field_review.html").read_text("utf8").replace("__BASE_STYLE__", css)
    check(page.count("__RECORDS__") == 1 and "__BASE_STYLE__" not in page, "Bad template")
    return page.replace("__RECORDS__", pack(bundle(*args)).replace("<", r"\u003c").replace("&", r"\u0026"))
