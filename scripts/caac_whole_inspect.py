"""Construct fresh review prompts only after both independent channels are sealed."""
import json

import caac_whole_tasks as task
from caac_whole_tasks import sg, ctx, ensure


def unique(pairs):
    result = {}
    for k, v in pairs:
        ensure(k not in result, "Duplicate JSON key")
        result[k] = v
    return result


def forbid(_):
    raise sg.Invalid("Non-finite JSON token")


def parse(text):
    ensure(isinstance(text, str) and len(text) <= 60000, "Invalid envelope")
    try:
        return json.loads(text, object_pairs_hook=unique, parse_constant=forbid)
    except (ValueError, RecursionError):
        raise sg.Invalid("Invalid JSON") from None


def load_items(raw, field):
    ensure(raw["usage"]["finish"] == "stop", "Incomplete response")
    out = parse(raw["text"])
    ensure(type(out) is dict and set(out) == {field} and type(out[field]) is list
           and 0 < len(out[field]) <= 64, "Invalid item list")
    return out[field]


def rule_id(sid, i, rule):
    return sg.digest(sg.pack([sid, i, rule]))[:8]


def items(sid, raw, controls):
    proposed = {}
    try:
        rules = load_items(raw["replies"]["whole"][sid], "rules")
    except sg.Invalid:
        rules = []
    for i, rule in enumerate(rules):
        key = rule_id(sid, i, rule)
        ensure(key not in proposed, "Duplicate proposal")
        proposed[key] = {"规则": rule}
    for key, q in controls[sid].items():
        ensure(key not in proposed, "Control collision")
        proposed[key] = {"问题": q["question"], "答复": q["answer"]}
    return proposed


def plan(cases, raw, controls):
    ensure(set(raw["replies"]["whole"]) == set(raw["replies"]["blind"]) == set(cases),
           "Both reads must precede review")
    jobs = []
    for sid, case in cases.items():
        proposals = items(sid, raw, controls)
        if not proposals:
            continue
        data = ctx.material(case)
        data["待核条目"] = [dict(id=k, **v) for k, v in sorted(proposals.items())]
        body = task.request(sid, "inspect", task.JUDGE, data, min(4800, 820 + 240 * len(proposals)))
        task.reserve(body)
        jobs.append(body)
    return jobs


def dependencies():
    return {p.name: sg.file_sha(p) for p in (task.PLAN, task.RAW, sg.ROOT / "scripts/caac_whole_inspect.py")}
