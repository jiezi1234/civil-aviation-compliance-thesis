"""Build an open, auditable pilot from the Q targets and archived raw proposals. No gold labels."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from contextlib import closing

import caac_direct_llm as direct
import caac_local_evidence as local
import caac_open_extract as ox
import caac_role_run as roles
import caac_source_graph as sg
from caac_source_graph import Invalid, digest, ensure, file_sha, pack

PANEL = direct.v.PANEL
OLD = direct.v.OUT
INPUT = sg.OUT / "动作与片段请求.json"
DRAFT = sg.OUT / "待核主张.json"
ROLES = dict(执行="actors", 接收="recipients", 被处理="recipients", 材料="materials",
             条件="conditions", 例外="exceptions", 时间="times")
PINS = {
    PANEL: "df0ac9cff26393ed355060c55eb0ee30ad656b29bb67e9324491eadf97a3df61",
    OLD / "动作记录.json": "91487d3fb34ff8148c8b91a1d56e4c5ba6b54f3f381a73edcd704c384adcb7f3",
    OLD / "动作证据.json": "90662a08e966860da9956d61306466efc562537c288d115fc595a5ffbaf296af",
    OLD / "角色记录.json": "d9b87e421ff0db906b7b857e0e714aaf3df720cfd69945610abc80c67cbe234b",
    direct.DB: "89170a7d953f670a8ead499de41931fafb823dbbaffab35ec7cfe51f82ca4e9a",
}


def read(path):
    return json.loads(path.read_bytes())


def term(item):
    return [item["start"], item["end"], item["text"]]


def old_action(item):
    return [item["kind"], [item["start"], item["end"], item["verb"]]]


def by_sample(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["sample_id"]].append(row)
    return groups


def normalize(plan, base, records):
    """Adapter for the existing normalizer. Empty role input, no observed links or fabricated model calls."""
    raw = roles.by_job(base)
    inv = {sid: roles.rc.inventory(job, raw[job["job_id"]]) for job, sid in plan}
    # Adapt the legacy engine's validation envelope to compute a deterministic zero-link pass.
    empty = [dict(sample_id=sid, job_id=job["job_id"], links=[], state="success", issues=[],
                  signature=roles.batch.fingerprint(inv[sid]), rounds=[], review_status="pending")
             for job, sid in plan]
    data = local.build(plan, base, records, empty, None)
    return inv, by_sample(data["facts"])


def standalone(db, sid, job):
    record = db.execute("SELECT * FROM calls WHERE sample=? AND step=?", (sid, direct.STEP)).fetchone()
    expected = direct.batch.fingerprint([direct.flash.URL, sid, direct.STEP, direct.payload(job)])
    ensure(record and record["state"] == "success" and record["id"] == expected and
           json.loads(record["usage"])["finish"] == "stop", "Unverifiable direct proposal")
    obj = json.loads(record["reply"], object_pairs_hook=ox.unique)
    ensure(isinstance(obj.get("events"), list), "Direct reply format")
    result = []
    for raw in obj["events"]:
        e = dict(raw)
        if e["kind"] in ("禁止", "许可"):
            e["raw_kind"], e["kind"] = e["kind"], "要求"
        if type(e.get("conditions")) is dict:
            e["raw_condition_shape"] = "object"
            e["conditions"] = [e["conditions"]]
        result.append(e)
    return result


def propose(row, inv, normalized, independent):
    text = row["body_text"]
    actions, terms, unlocated = [], [], []
    for item in inv["candidates"].values():
        terms.append((term(item), "inventory"))

    def add(value, field, channel, kind, number):
        try:
            v = ox.literal(text, value)
            if field == "focus":
                actions.append((kind, v, channel))
                prefix = re.match(r"^(?:应当|不得|可以|不准|必须|禁止|进行|加以|予以|给予|再次)+(?:再次)?(?=.{2,})", v[2])
                if prefix:
                    a, b = v[0] + prefix.end(), v[1]
                    actions.append((kind, [a, b, text[a:b]], "alternative"))
            else:
                terms.append((v, channel))
        except Invalid as exc:
            unlocated.append(dict(channel=channel, event=number, field=field, selector=value, reason=str(exc)))
            # Offer all possible locations as alternatives. No action or relation is assigned by proximity.
            word = value[0] if isinstance(value, list) and value else value
            if isinstance(word, str) and word.strip() and len(word) <= len(text):
                for a in ox.positions(text, word):
                    v = [a, a + len(word), word]
                    if field != "focus":
                        terms.append((v, "ambiguous"))
                    elif kind in ox.KINDS:
                        actions.append((kind, v, "ambiguous"))

    for n, fact in enumerate(normalized):
        event = fact["fact"]
        kind = event["kind"]
        if kind not in ox.KINDS:
            continue
        if fact.get("action") and fact["status"] != "quarantine":
            actions.append((kind, term(fact["action"]["focus"]), "normalized"))
        else:
            add(event["focus"], "focus", "unresolved", kind, n)
        for field in ox.FIELDS:
            for part in event[field]:
                add(part, field, "upstream", kind, n)
    for n, event in enumerate(independent):
        kind = event.get("kind")
        ensure(kind in ox.KINDS, "Unknown direct proposal")
        add(event["focus"], "focus", "independent", kind, n)
        for field in ox.FIELDS:
            for value in event.get(field, []):
                if field == "conditions" and isinstance(value, dict):
                    for member in next(iter(value.values())):
                        add(member, field, "independent", kind, n)
                else:
                    add(value, field, "independent", kind, n)
    packet = ox.prepare(row, actions, terms)
    deviations = [dict(event=i, raw_kind=e.get("raw_kind"), condition_shape=e.get("raw_condition_shape"))
                  for i,e in enumerate(independent) if "raw_kind" in e or "raw_condition_shape" in e]
    return dict(packet=packet, request_id=ox.request_id(packet), unlocated=unlocated, deviations=deviations,
                old_actions=[old_action(x) for x in inv["slots"].values()],
                old_terms=[term(x) for x in inv["candidates"].values()])


def build_inputs(db):
    for path, expected in PINS.items():
        if path.name != "角色记录.json":
            ensure(file_sha(path) == expected, "Frozen input drift " + path.name)
    base, records = read(OLD / "动作证据.json"), read(OLD / "动作记录.json")
    panel = read(PANEL)["samples"]
    plan = [(s["job"], s["sample_id"]) for s in panel]
    inv, normalized = normalize(plan, base, records)
    batches = {}
    with closing(sg.readonly(direct.DB)) as direct_db:
        for job, sid in plan:
            target, = job["targets"]
            row = sg.get_clause(db, target["unit_id"])
            ensure(row["body_text"] == target["text"] and target["start"] == 0 and
                   row["doc_version_id"] == target["doc_version_id"] and
                   row["body_sha256"] == target["body_sha256"], "Target drift")
            independent = standalone(direct_db, sid, job)
            batches[sid] = propose(row, inv[sid], normalized[sid], independent)
    ensure(len(batches) == 24, "Missing pilot input")
    return dict(version="open-input-v1", snapshot=sg.SNAPSHOT, prompt_sha=digest(ox.PROMPT),
                samples=batches), inv


def suggestions(batch, inv, record, standalone_events):
    """Return hypotheses, never facts. Do not transfer links across an action change."""
    packet = batch["packet"]
    text = packet["text"]
    source = packet["source"]
    claims = {a["key"]: dict(action=a, source=source, review_status="pending", links=[],
                             formula_hints=[], limitations=["unreviewed_source", "scope_unknown",
                                                            "modality_unknown", "version_unresolved"])
              for a in packet["actions"]}
    held = []
    if record is not None:
        ensure(record["signature"] == roles.batch.fingerprint(inv) and record["state"] == "success"
               and not record["issues"], "Historical inventory drift")
        for r in record["links"]:
            slot = inv["slots"][r["slot"]]
            kind, focus = old_action(slot)
            key = ox.action_key(source, kind, focus)
            evidence = sg.span(text, *term(r))
            link = dict(channel="legacy", role=r["role"], field=ROLES.get(r["role"]), span=evidence)
            if key not in claims or "normalized" not in claims[key]["action"]["channels"]:
                held.append(dict(link, reason="action_changed", previous=[kind, focus]))
            elif r["pending"]:
                held.append(dict(link, reason="unresolved", previous=[kind, focus]))
            else:
                claims[key]["links"].append(link)
    else:
        ensure(not inv["slots"], "Missing legacy links")
    for n, e in enumerate(standalone_events):
        try:
            focus = ox.literal(text, e["focus"])
            key = ox.action_key(source, e["kind"], focus)
            ensure(key in claims and "independent" in claims[key]["action"]["channels"], "unknown_action")
        except Invalid as exc:
            held.append(dict(channel="independent", reason=str(exc), event=n, unresolved=e))
            continue
        if "raw_kind" in e or "raw_condition_shape" in e:
            claims[key]["limitations"].append("input_deviation:" + str(n))
        for field in ox.FIELDS:
            for value in e.get(field, []):
                group = isinstance(value, dict)
                if group:
                    ensure(field == "conditions" and len(value) == 1, "Malformed formula")
                    logic, candidates = next(iter(value.items()))
                    ensure(logic in ("all", "any") and type(candidates) is list, "Unknown group")
                else:
                    candidates = [value]
                resolved = []
                for v in candidates:
                    try:
                        evidence = ox.literal(text, v)
                        ensure(evidence[1] <= focus[0] or evidence[0] >= focus[1], "action_overlap")
                        resolved.append(evidence)
                        claims[key]["links"].append(dict(channel="independent", field=field, span=evidence))
                    except Invalid as exc:
                        held.append(dict(channel="independent", reason=str(exc), event=n,
                                         key=key, field=field, selector=v))
                if group:
                    claims[key]["formula_hints"].append(dict(logic=logic, members=resolved,
                                                             complete=len(candidates) == len(resolved)))
    for claim in claims.values():
        for field in ox.FIELDS:
            parts = {ch: {tuple(x["span"]) for x in claim["links"]
                          if x["field"] == field and x["channel"] == ch}
                     for ch in ("legacy", "independent")}
            if parts["legacy"] != parts["independent"]:
                claim["limitations"].append("disagree:" + field)
        claim["content_id"] = digest(pack(claim))
    return dict(claims=list(claims.values()), held=held, trusted=False)


def replay(inputs, inv):
    path = OLD / "角色记录.json"
    ensure(file_sha(path) == PINS[path], "Role ledger drift")
    legacy = {x["sample_id"]: x for x in read(path)}
    samples = {}
    with closing(sg.readonly(direct.DB)) as original:
        for s in read(PANEL)["samples"]:
            sid = s["sample_id"]
            suggestions_b = standalone(original, sid, s["job"])
            samples[sid] = suggestions(inputs["samples"][sid], inv[sid], legacy.get(sid), suggestions_b)
    return dict(version="proposal-review-v1", input_sha=digest(pack(inputs)), review_status="pending",
                samples=samples)


def run():
    with closing(sg.readonly()) as db:
        inputs, inv = build_inputs(db)
    sg.save(INPUT, inputs)
    drafts = replay(inputs, inv)
    sg.save(DRAFT, drafts)
    print(len(inputs["samples"]), file_sha(INPUT), file_sha(DRAFT))


if __name__ == "__main__":
    run()
