"""Disambiguate exact repetitions by local prerequisites, never by model output order."""
from collections import defaultdict
from copy import deepcopy
import re

import caac_whole_decode as dec
import caac_whole_structure as st
from caac_whole_tasks import sg, ensure, ctx
from caac_whole_roles import cut, note, change, unique

PREFIX = re.compile(r"^第[0-9０-９.．一二三四五六七八九十百千]+\s*条")
REFERENCE = re.compile(r"^第[一二三四五六七八九十百千0-9０-９.．]+\s*条(?:\s*[（(]\w+[)）])?(?:款)?$")
DEICTIC = re.compile(r"^(这类|此类|上述|该)([^，。；;的]{1,10})的")
DENY = {"不能", "不得", "严禁", "禁止", "不准"}
ALLOW = {"可", "可以", "方可", "准予", "有权"}


def ambiguous(node, field):
    values = [x["raw"] for x in node["issues"] if x["field"] == field and
              x["code"] == "ambiguous" and type(x["raw"]) is str]
    return values[0] if len(values) == 1 else None


def domain(text, b, condition):
    if condition[1] > b[0] or not dec.contains(dec.around(text, b),condition):
        return False
    return re.fullmatch(r"[，,\s]*(?:才|始|则|方|应当)?", text[condition[1]:b[0]]) is not None


def gap_rows(primary):
    rows = {}
    for r in primary["rules"]:
        for a in r["acts"]:
            if a["h"] or a["b"]:
                continue
            h, b = ambiguous(a,"h"), ambiguous(a,"b")
            if h and b and b.count(h) == 1:
                rows[a["id"]] = (r, a, h, b)
    return rows


def resolve(c, primary):
    t = c["T"]["span"][2]
    located, pools = [], defaultdict(list)
    for key, (r, a, h, b) in gap_rows(primary).items():
        matches = dec.pieces(t, b)
        if len(matches) < 2:
            continue
        h0 = b.index(h)
        # An explicitly anchored prerequisite immediately before a repeated body can disambiguate it.
        relevant = [(p, q) for p in matches for q in r["cond"] if domain(t, p, q)]
        if len(relevant) == 1:
            body, cue = relevant[0]
            located.append(dict(b=body, h=cut(t, body[0]+h0, body[0]+h0+len(h)), keys=[key],
                                method="adjacent_condition", conditions=[cue], actor=None, mode=r["m"]))
        elif (not relevant and not r["cond"] and not r["s"] and r["m"] in ("应", "禁", "可")
              and not r["exc"] and not any(a[f] for f in dec.FIELDS)):
            actor = ambiguous(r, "s")
            modal = ambiguous(r, "cue")
            if actor and modal and b.startswith(modal) and not any(
                    e["field"] in {"to", "docs", "time", "num", "alt"} for e in a["issues"]):
                pools[(actor, modal, r["m"], h, b)].append(key)
    # Identical unnumbered proposals have no one-to-one identity. Restore the SET only:
    # all have the same projected signature, with a unique local subject at each location.
    for (name, modal, mode, h, b), keys in pools.items():
        matches = dec.pieces(t, b)
        if len(keys) != len(matches) or len(matches) < 2:
            continue
        choices = []
        for body in matches:
            sentence = dec.around(t, body)
            actors = [x for x in dec.pieces(t,name) if dec.contains(sentence,x) and
                      x[1] <= body[0] and not re.search(r"另|其他|不再|不得|禁止|其他人|如(?:果)?|但|除|若|一旦|必须",
                                                        t[x[1]:body[0]])]
            if len(actors) != 1 or len(t[actors[0][1]:body[0]]) > 40:
                break
            a = body[0] + b.index(h)
            choices.append(dict(b=body, h=cut(t,a,a+len(h)), keys=sorted(keys), actor=actors[0],
                                method="identical_set_not_order", mode=mode, conditions=[]))
        if len(choices)==len(keys) and len({q["actor"][0] for q in choices}) == len(keys):
            located.extend(choices)
    return located


def unique_candidate(t, c, item):
    h, body = item["h"], item["b"]
    site = dict(id="site-"+sg.digest(sg.pack([c["T"]["unit_id"],h,item["keys"]]))[:24],
                source={k:c["T"][k] for k in ("unit_id","doc_version_id","file_sha256","body_sha256")},
                event=dict(cue=None))
    candidate = st.subordinate(t, site, h, item["actor"], item["mode"], item["method"], cond=item["conditions"])
    del candidate["parent"]
    candidate["origin"]["unassigned_proposals"] = item["keys"]
    candidate["bodies"] = [body]
    if m := re.match(r"应当|必须|可以|方可|不得|禁止|不能|不准",body[2]):
        candidate["event"]["cue"] = cut(t,body[0],body[0]+m.end())
    if not item["actor"]:
        change(candidate,"actor_unresolved",True)
    if body[1] > h[1] and re.match(r"颁发|签发|提交|取得|发放|报送",h[2]):
        obj = cut(t,h[1],body[1])
        if st.roles.is_doc(obj):
            candidate["event"]["materials"]=[obj]
    return candidate


def resolve_owner(t, card, primary):
    event = card["event"]
    h = event["focus"]
    if event["actors"] or card["subjects"]["topics"]:
        return
    cues = {ambiguous(r,"s") for r in primary["rules"] if r["id"] in card["review"]["rule"]}
    if len(cues)!=1:
        return
    word = next(iter(cues))
    if not word or not (st.ACTOR_KIND.search(word) or re.search("局方$|持有人$|主管机关$",word)):
        return
    start = dec.around(t,h)[0]
    options = [s for s in dec.pieces(t,word) if start<=s[0]<h[0] and
               re.fullmatch(r"(?:在[^，。；]{1,24}时[，,])?(?:将|应当|必须|可|可以)?(?:在[^，。；]{1,24}上)?",
                            t[s[1]:h[0]]) and not re.search(r"[向给与对]$", t[start:s[0]])]
    if len(options) == 1:
        value = options[0]
        card["subjects"]["basis"].append(dict(type="local_actor_disambiguation", span=value))
        event["actors"] = card["subjects"]["resolved"] = [value]
        change(card, "local_actor_disambiguation")
        change(card, "actor_revision", True)


def branch_antecedent(t, card):
    e = card["event"]
    h = e["focus"]
    if len(e["actors"]) != 1:
        return
    actor = e["actors"][0]
    m = DEICTIC.match(actor[2])
    if not m:
        return
    x = cut(t, actor[0],actor[0]+m.end(2))
    prior = list(dec.END.finditer(t[:actor[0]]))
    if not prior or t[prior[-1].end():actor[0]].strip():
        return
    a, b = (prior[-2].end() if len(prior)>1 else 0), prior[-1].start()
    txt = t[a:b]
    # A licensing branch must have an explicit issuing action and the named object before the break.
    clause = re.search(r"(?:颁发|授予|签发|发放|取得|获得)([^，。；]{0,44}?"+ re.escape(m[2]) + r")$",txt)
    if clause and m[2] != "人员" and not re.search(r"不得|不予|严禁|不能",txt):
        antecedent = cut(t,a+clause.start(1),a+clause.end(1))
        card["coreference"].append(dict(mention=x, antecedent=antecedent, link="preceding_grant", state="inspect"))
        note(card,"branch_context",cut(t,a,b))
        change(card,"antecedent_scope",True)
    if e["mode"] in {"可","禁"}:
        zone = dec.around(t,h,dec.SMALL)
        m = re.search(r"(?:可以|方可|可|不得|不能|禁止|不准)(在[^，,。；]{2,38}(?:中|期间|时))$",t[zone[0]:h[0]])
        if m and not e["conditions"]:
            e["conditions"] = [cut(t, zone[0]+m.start(1), zone[0]+m.end(1))]
            change(card,"branch_activity_scope")


def actor_exception(t, card, primary):
    e, h = card["event"], card["event"]["focus"]
    for r in primary["rules"]:
        if r["id"] not in card["review"]["rule"]:
            continue
        for ex, subject in r["exc"]:
            if subject not in e["actors"] or not ex[2].endswith("除外"):
                continue
            if (h[1] <= ex[0] and t[ex[0]-1:ex[0]] in ("（","(") and t[ex[1]:ex[1]+1] in (")","）")
                    and dec.contains(dec.around(t,h,dec.SMALL),ex)):
                note(card,"actor_exception_scope",ex)
                card["exceptions"].append(dict(type="actor_candidate",target=subject,exception=ex))
                e["exceptions"] = unique(e["exceptions"]+[ex])
                change(card,"actor_exception",True)
            elif ex[1] < h[0] and dec.contains(dec.around(t,h),ex):
                note(card,"preceding_exception_unresolved",ex)
                change(card,"adjacent_exception_scope",True)


def apply(c, source, primary):
    result = deepcopy(source)
    t = c["T"]["span"][2]
    occupied = {tuple(x["event"]["focus"]) for x in result["cards"]}
    items = resolve(c, primary)
    result["recovered"] = []
    for item in items:
        if tuple(item["h"]) in occupied or any(dec.overlaps(z["span"],item["h"]) for z in result["zones"]):
            continue
        occupied.add(tuple(item["h"]))
        card = unique_candidate(t,c,item)
        result["recovered"].append(dict(item,id=card["id"]))
        result["cards"].append(card)
    for card in result["cards"]:
        resolve_owner(t,card,primary)
        branch_antecedent(t,card)
        actor_exception(t,card,primary)
    result["cards"].sort(key=lambda x:x["event"]["focus"])
    return result
