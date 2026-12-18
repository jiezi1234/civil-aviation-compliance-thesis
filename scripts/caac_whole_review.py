"""Check independent reviews against request identities and source text before counting them."""
from collections import Counter, defaultdict

import caac_whole_decode as dec
import caac_whole_focus as focus
import caac_whole_inspect as inspect
from caac_whole_tasks import sg, ensure, ROOT, ctx

AUDIT = ROOT / "复核判定与对照题.json"
GOOD, BAD = {"支持", "可省"}, {"反驳", "无据", "缺项"}
TAGS = GOOD | BAD | {"待定"}


def quote(c, source, text):
    if type(source) is not str:
        return None
    if source == "T":
        packet = c["T"]
    else:
        packet = c["context"].get(source)
        if not any(x["ref"] == source and x["authority"] == "context_only" and
                   x["status"] == "pending" for x in c["links"]):
            return None
    if not packet:
        return None
    matches = dec.pieces(packet["span"][2], text)
    if len(matches) != 1:
        return None
    return dict(source=source, span=matches[0])


def ballots(case, record, requested):
    by_id, unexpected = defaultdict(list), []
    try:
        votes = inspect.load_items(record, "checks")
    except sg.Invalid as exc:
        votes = []
        unexpected.append(str(exc))
    key_type = type(next(iter(requested)))
    for rank, v in enumerate(votes):
        if type(v) is not dict or type(v.get("id")) is not key_type or v["id"] not in requested:
            unexpected.append(rank)
        else:
            by_id[v["id"]].append(v)
    out = {}
    for key, real in requested.items():
        group = by_id[key]
        row = out[real] = dict(reply=record["id"], key=key, tag=None, evidence=[], reason=None,
                               errors=[], usable=False)
        if len(group) != 1:
            row["errors"].append("duplicate_id" if group else "missing")
            continue
        v = group[0]
        if set(v) - {"id", "v", "q", "why", "extra"}:
            row["errors"].append("unknown_keys")
        if type(v.get("v")) is not str or v["v"] not in TAGS:
            row["errors"].append("bad_tag")
        else:
            row["tag"] = v["v"]
        if type(v.get("why")) is not str or not v["why"].strip():
            row["errors"].append("bad_reason")
        else:
            row["reason"] = v["why"]
        if q := quote(case, "T", v.get("q")):
            row["evidence"].append(q)
        else:
            row["errors"].append("unanchored")
        extra = v.get("extra", [])
        if not isinstance(extra, list):
            row["errors"].append("bad_extra")
        else:
            for pair in extra:
                if type(pair) is list and len(pair) == 2 and (q := quote(case, *pair)):
                    row["evidence"].append(q)
                else:
                    row["errors"].append("unanchored_extra")
        row["usable"] = not row["errors"]
    return out, unexpected


def first_review(cases, raw, reviews, controls):
    out, bad = {}, {}
    ensure(set(reviews) == set(cases), "Incomplete initial reviews")
    for sid, case in cases.items():
        requested = {k: ("repeat/" if "问题" in obj else "rule/") + k
                     for k, obj in inspect.items(sid, raw, controls).items()}
        out[sid], bad[sid] = ballots(case, reviews[sid], requested)
    return dict(votes=out, unexpected=bad)


def second_review(cases, replies, mapping):
    out, bad = {sid: {} for sid in cases}, {}
    ensure(set(replies) == set(mapping), "Missing forms")
    for uid, refs in mapping.items():
        sid = uid.split("/")[0]
        requested = dict(enumerate(refs, 1))
        data, bad[uid] = ballots(cases[sid], replies[uid], requested)
        ensure(len(data) == len(refs) and not set(out[sid]).intersection(data), "Repeated question")
        out[sid].update(data)
    return dict(votes=out, unexpected=bad)


def score(cases, votes, pool, prefix):
    rows, matrix = [], defaultdict(Counter)
    for sid, values in pool.items():
        for k, truth in (values.items() if isinstance(values, dict) else enumerate(values)):
            key = prefix + "/" + str(k)
            v = votes[sid][key]
            y = truth["expected"]
            tag = v["tag"] if v["usable"] else "无效"
            spans = dec.pieces(cases[sid]["T"]["span"][2], truth["anchor"])
            overlap = any(dec.overlaps(s, r["span"]) for s in spans for r in v["evidence"] if r["source"] == "T")
            matrix[y][tag] += 1
            rows.append(dict(sid=sid, key=key, expected=y, raw=v["tag"], tag=tag, valid=v["usable"],
                             anchor_overlap=overlap, correct=tag == y, risk=y in BAD, adverse=tag in BAD,
                             decision_ok=(tag in BAD and y in BAD) or (tag in GOOD and y in GOOD)))
    stats = dict(total=len(rows), exact=sum(x["correct"] for x in rows),
                 tagged_exact=sum(x["raw"] == x["expected"] for x in rows),
                 anchored=sum(x["valid"] for x in rows),
                 anchored_near_key=sum(x["valid"] and x["anchor_overlap"] for x in rows),
                 correct_near_key=sum(x["correct"] and x["anchor_overlap"] for x in rows),
                 risky=sum(x["risk"] for x in rows), acceptable=sum(not x["risk"] for x in rows),
                 risk_found=sum(x["risk"] and x["adverse"] for x in rows),
                 false_accept=sum(x["risk"] and x["tag"] in GOOD for x in rows),
                 false_alarm=sum(not x["risk"] and x["adverse"] for x in rows),
                 accepted=sum(not x["risk"] and x["tag"] in GOOD for x in rows),
                 decision_ok=sum(x["decision_ok"] for x in rows))
    if prefix == "contrast":
        stats["pair_both_correct"] = sum(all(x["decision_ok"] for x in rows if x["sid"] == sid) for sid in pool)
        stats["pair_both_exact"] = sum(all(x["correct"] for x in rows if x["sid"] == sid) for sid in pool)
    return dict(stats=stats, confusion={k: dict(v) for k, v in matrix.items()}, rows=rows)


def counts(votes, prefix):
    values = [v for c in votes.values() for k, v in c.items() if k.startswith(prefix + "/")]
    tags = Counter(v["tag"] if v["usable"] else "无效" for v in values)
    return dict(count=len(values), tags=dict(tags), errors=dict(Counter(e for v in values for e in v["errors"])))


def build(cases, raw, controls, reviews, pairs, second, mapping):
    first = first_review(cases, raw, reviews, controls)
    later = second_review(cases, second, mapping)
    return dict(round1=first, round2=later,
                tests=dict(initial=score(cases, first["votes"], controls, "repeat"),
                           repeated=score(cases, later["votes"], controls, "repeat"),
                           contrasts=score(cases, later["votes"], pairs, "contrast")),
                groups=counts(first["votes"], "rule"), acts=counts(later["votes"], "act"))


def summary(report):
    for key, row in report["tests"].items():
        print(key, row["stats"])
    print("groups", report["groups"], "acts", report["acts"])


FROZEN = {
    focus.LOCK: "a939558d77d23f24749a1dfc46dff801f4e24a8196d0eabd662b1d687695f302",
    focus.REPLIES: "cca4284a24539fee0085258134f07e37d61a1947705ad50812c83f1b04cd8526",
    focus.JOURNAL: "3f76e3709f26f5b1ab87af1007faadbdd9dc18cda76037c8ccf4f1bbacbfdae9",
}


def replay():
    from contextlib import closing
    for path, sha in FROZEN.items():
        ensure(sg.file_sha(path) == sha, "Review archive changed: " + path.name)
    before, jobs, mapping = focus.prepare()
    with closing(sg.readonly(focus.JOURNAL)) as db:
        paid, held = focus.check(db, before, jobs)
        additional = focus.run.snapshot(db, jobs, focus.LOCK)
        ensure(additional == ctx.read(focus.REPLIES), "Changed atomic checks")
    cases, raw = ctx.read(ctx.CONTEXT)["cases"], ctx.read(focus.RAW)
    original = ctx.read(focus.task.REVIEWS)
    report = build(cases, raw, ctx.read(focus.run.PROBES), original["replies"]["inspect"],
                   ctx.read(focus.PAIRS), additional["replies"]["inspect"], mapping)
    report["cost"] = dict(calls=len(before)+len(jobs), paid=paid, held=held, scale=focus.task.SCALE,
                          cap=focus.task.CAP, models=dict(sum((Counter(x["models"]) for x in
                          (raw, original, additional)), Counter())), tokens=dict(sum((Counter(x["tokens"])
                          for x in (raw, original, additional)), Counter())))
    return report


if __name__ == "__main__":
    report = replay()
    sg.save(AUDIT, report)
    summary(report)
    print(report["cost"])
