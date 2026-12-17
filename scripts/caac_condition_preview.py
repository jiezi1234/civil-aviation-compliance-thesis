"""Post-hoc development experiment. Retain A and propose bounded whole-list substitutions."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from copy import deepcopy
import json
import re

import caac_holdout_score as score
import caac_typed_roles as typed
from caac_typed_roles import pilot, ox, sg, ensure, read, pack, file_sha

GRAPH = sg.OUT / "条件补充候选图.json"
COMPARISON = sg.OUT / "条件补充对照.json"
OLD = pilot.OLD / "主体与条件证据.json"
OLD_PIN = "658f284ff7f6b49bf665d9c5377d7fcd13f6d273a9bdc952c26fdd6da3d58e7b"
TYPED_PIN = "e99ea6469bfc1f24c9b7d67f050e272635a77e8ed7ebfd4d1b90d0027121dd8f"
ANY = re.compile(r"(?:下列|以下|如下)(?:情形|条件|情况|行为)之一")
ALL = re.compile(r"同时(?:符合|具备|满足)(?:下列|以下|如下)条件")
VERBS = ("应当", "应", "必须", "不得", "不准", "禁止", "严禁", "可以", "可", "应由")
NODE_TYPES = dict(actors="Actor", recipients="Actor", materials="Material", conditions="Condition",
                  exceptions="Condition")


def link_type(kind, field):
    return dict(actors="ENFORCED_BY" if kind=="后果" else "RESPONSIBLE",
                recipients="TARGETS_PARTY" if kind=="后果" else "NOTIFIES", materials="USES_MATERIAL",
                conditions="REQUIRES_CONDITION", exceptions="EXCEPT_WHEN")[field]


def select_list(packet, original, modal, reply):
    """A model may propose scope, but the explicit connector and every member must be independently found."""
    text = packet["text"]
    if not reply["accounted"] or reply["rejected"] or len(packet["lists"]) != 1:
        return None
    if not modal or modal[2] not in VERBS or original["kind"] != "要求":
        return None
    mid = sg.span(text, *modal)
    a,b,_ = sg.span(text, *original["focus"])
    peers = [e for e in reply["events"] if e["kind"]==original["kind"] and e["focus"]==original["focus"]]
    if len(peers) != 1:
        return None
    e = peers[0]
    ensure(e["source"]==packet["source"] and
           e["key"]==ox.action_key(e["source"], e["kind"], e["focus"]), "Rebound anchor drift")
    group, = packet["lists"]
    if group["issues"] or e["groups"] != ["G01"] or e["conditions"] != group["members"]:
        return None
    logic = group["logic_hint"]
    if logic not in ("any", "all") or e["logic"] not in (logic, "unknown"):
        return None
    if any(x[0]=="conditions" for x in e["issues"]):
        return None
    members = [sg.span(text,*v) for v in group["members"]]
    marker = ox.MARK.search(text)
    if not marker or marker.start() <= b or not text[:marker.start()].rstrip().endswith((":", "：")):
        return None
    if list(ox.lists(text)) != [group] or not 2 <= len(members) == len(list(ox.MARK.finditer(text))):
        return None
    intro = text[:marker.start()]
    cues = [(k, m) for k, pattern in (("any", ANY), ("all", ALL)) for m in pattern.finditer(intro)]
    if len(cues)!=1 or cues[0][0]!=logic:
        return None
    _, cue = cues[0]
    if not cue.end() <= mid[0] < mid[1] <= a or re.search(r"[。；;]", intro[cue.end():]):
        return None
    # Never delete a condition external to the list or its connector.
    for x, y, value in original["conditions"]:
        if x < 0 or y <= x or text[x:y]!=value:
            return None
        inside = any(i <= x < y <= j for i,j,_ in members)
        lead = x <= cue.start() and y >= cue.end() and y <= mid[0] and \
            re.fullmatch(r"(?:遇有|具有|有|存在)?"+re.escape(cue[0])+r"(?:的|时)?", value)
        if not inside and not lead:
            return None
    return dict(logic=logic, cue=[cue.start(),cue.end(),cue[0]], members=members,
                action_key=e["key"], old=original["conditions"], typed_issues=e["issues"],
                old_modal=mid, state="pending")


def build_records(inputs, output, original):
    source = pilot.by_sample(original["facts"])
    samples = {}
    for sid, case in inputs["samples"].items():
        packet, reply = case["packet"], output["samples"][sid]
        ensure(typed.request_id(packet)==reply["request_id"] and reply["review_status"]=="pending",
               "Stale role response")
        records = []
        for f in source[sid]:
            if f["fact"]["kind"] not in ox.KINDS:
                continue
            ensure(f["sample_id"] == sid and packet["source"]["unit_id"]==f["unit_id"] and
                   packet["source"]["doc_version_id"]==f["doc_version_id"], "Foreign scope")
            event = json.loads(pack(score.as_event(f, original["spans"])))
            act = f.get("action") or {}
            if act:
                ensure(event["focus"] == pilot.term(act["focus"]), "Different final head")
            modal = pilot.term(act["modal"]) if act.get("modal") else None
            change = select_list(packet, event, modal, reply)
            draft = deepcopy(event)
            if change is not None:
                draft["conditions"] = change["members"]
            records.append(dict(sid=sid, source=packet["source"], original=event, draft=draft, change=change,
                                action_key=ox.action_key(packet["source"], draft["kind"], draft["focus"]),
                                fact_id=f["fact_id"], status=f["status"], remaining=f["remaining"],
                                modal=modal, action_code=act.get("action_code"), threshold=act.get("threshold"),
                                qualifiers=f["fact"]["qualifiers"]))
        samples[sid] = records
    return samples


def node_id(kind, key):
    return kind + "-" + sg.digest(pack(key))[:32]


def project(db, samples):
    """A candidate-only adjacency list. Materialize no edge or property from an unlocated quote."""
    nodes, links, evidence, invalid, patches = {}, {}, {}, [], []
    for sid, records in samples.items():
        if not records:
            continue
        row = sg.get_clause(db, records[0]["source"]["unit_id"])
        uid, text = row["unit_id"], row["body_text"]
        nodes[uid] = dict(type="ClauseVersion", source=records[0]["source"], review_status="pending")

        def proof(piece):
            sg.span(text, *piece)
            key = node_id("span", [uid,row["body_sha256"],piece])
            evidence[key] = dict(unit_id=uid, body_sha256=row["body_sha256"], span=piece)
            return key

        def edge(start, rel, stop, ids, index):
            key = node_id("edge", [start,rel,stop,ids,index])
            ensure(key not in links, "Duplicate link")
            links[key] = dict(src=start, rel=rel, dst=stop, evidence=ids, index=index, review_status="pending")
            return key

        for r in records:
            ensure(all(row[k]==v for k,v in r["source"].items()), "Source drift")
            d = r["draft"]
            focus = proof(d["focus"])
            k = node_id("Requirement", r["action_key"])
            ensure(k not in nodes, "Duplicate action")
            nodes[k] = n = dict(type="Requirement", sid=sid, source=r["source"], fact_id=r["fact_id"],
                                kind=d["kind"], focus=focus, action_key=r["action_key"],
                                modal=proof(r["modal"]) if r["modal"] else None, timing=[],
                                logic="unknown", cue=None, threshold=r["threshold"], action_code=r["action_code"],
                                qualifiers=r["qualifiers"], source_status=r["status"], remaining=r["remaining"],
                                review_status="pending")
            edge(uid,"STATES",k,[focus],0)
            if r["change"]:
                n.update(logic=r["change"]["logic"], cue=proof(r["change"]["cue"]))
                patches.append(dict(requirement=k, **r["change"]))
            for field in ox.FIELDS:
                for i, term in enumerate(d[field]):
                    if term[:2] == [-1,-1]:
                        invalid.append(dict(requirement=k,field=field,index=i,term=term,reason="unlocated"))
                        continue
                    ref = proof(term)
                    if field == "times":
                        n["timing"].append(ref)
                        continue
                    typ = NODE_TYPES[field]
                    end = node_id(typ,ref)
                    nodes[end] = dict(type=typ, ref=ref, review_status="pending")
                    ids = [focus,ref]
                    if field=="conditions" and n["cue"]:
                        ids.append(n["cue"])
                    edge(k,link_type(d["kind"],field),end,ids,i)
    return dict(version="dev-condition-supplement-1", snapshot=sg.SNAPSHOT, channel="development",
                review_status="pending", nodes=nodes, edges=links, spans=evidence, quarantined=invalid,
                changes=patches, issued=0)


def generate():
    ensure(file_sha(OLD)==OLD_PIN and file_sha(typed.REPLIES)==TYPED_PIN and
           file_sha(pilot.INPUT)==typed.baseline.INPUT_PIN, "Trial artifacts changed")
    samples = build_records(read(pilot.INPUT), read(typed.REPLIES), read(OLD))
    with closing(sg.readonly()) as db:
        data = project(db,samples)
    return samples, data


def evaluate(samples):
    import caac_open_audit as audit
    import caac_open_eval as ev
    ensure(file_sha(pilot.direct.v.LABELS)==pilot.direct.base.LABEL_SHA, "Benchmark drift")
    labels = read(pilot.direct.v.LABELS)
    rows, output = [], {}
    for r in labels["samples"]:
        sid = r["sample_id"]
        d = samples[sid]
        events = [x["draft"] for x in d]
        rows.append(dict(sample_id=sid,scores=ev.metrics(r["reference"],events)))
        output[sid] = dict(events=[dict(x["draft"],logic=(x["change"] or {}).get("logic","unknown")) for x in d])
    expected = read(pilot.OLD / "分阶段评分.json")["current"]
    for x in expected:
        ensure(x["predicted"]==[f["original"] for f in samples[x["sample_id"]]], "Baseline changed")
    return dict(stats=ev.aggregate(r["scores"] for r in rows), rows=rows, graph_sha=file_sha(GRAPH),
                groups=audit.check_groups(labels, output), scope="post_hoc_Q_only", published=0)


if __name__ == "__main__":
    records, draft = generate()
    sg.save(GRAPH, draft)
    r = evaluate(records)
    sg.save(COMPARISON, r)
    print(pack({k: len(draft[k]) for k in ("nodes","edges","spans","quarantined","changes")}))
    print(pack({k: r["stats"][k] for k in ("action","relation","complete","conditions")}))
    print(pack(r["groups"]))
