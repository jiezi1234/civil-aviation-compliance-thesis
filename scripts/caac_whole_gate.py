"""Source-based field objections. The result is an engineering triage, never a legal conclusion."""
import re
import unicodedata
from collections import Counter

import caac_whole_decode as dec
import caac_whole_scope as subject
import caac_whole_review as rv
from caac_whole_tasks import sg, ensure, ctx

MODAL = re.compile(r"不得|严禁|不准|不应当|禁止|不应|不能|应当|必须|方可|可以|有权|须|应(?!急|对|用|变)")
KIND = {"禁":{"不得","严禁","不准","禁止","不能","不应","不应当"},
        "应":{"应当","必须","应","须"}, "可":{"方可","可以","有权"}}
NONPERSON = re.compile(r"^(?:本(?:规则|条例|规定|规程|办法|标准)|第[0-9０-９.．]+\s*条(?:[（(].{1,3}[）)]款?)?)$")
CLOSE = re.compile(r"[（(]([^，。；;（）()]{1,35}除外)[）)]")
DIRECT = re.compile(r"(?:(?:^|[，,])(?:由)?)([^，,；。]{2,24}?)(?=(?:应当|必须|不得|禁止|可以|有权|须|严禁|不能|不准|不应|方可))")
ACTOR = re.compile(r"(?:人|单位|主任|部门|机关|机构|管理局|公司|委员会|中心|企业|局方|员|机长|组织|机场|科室|处室|站长)$")
BY_PERSON = re.compile(r"由([^，,。；;：\n]{1,15}负责人)(?=责令|向|对|实施|办理|组织|执行|核实|负责)")
START = re.compile(r"^第[一二三四五六七八九十百千0-9０-９.．]+\s*条\s*")
NUMBER = re.compile(r"(?:至少|不少于|不低于|不超过|超过|不得超过|不得少于)?\s*[0-9０-９]+(?:[.．][0-9０-９]+)?\s*"
                    r"(?:个学时|学时|小时|分钟|年|日|天|元|万元|次|人|[%％])(?:内|前|后|以上|以下)?")


def stated_actor(t,h):
    clause = dec.around(t,h,dec.SMALL)
    owner = [m for m in BY_PERSON.finditer(t,clause[0],clause[1]) if m.end()<=h[0]]
    if len(owner)==1:
        return ctx.span(t,owner[0],1)
    by = subject.formal_owner(t,h)
    if by:
        return by["span"]
    z = dec.around(t,h,dec.SMALL)
    start = z[0]
    if start==0 and (title:=START.match(t)):
        start=title.end()
    m = DIRECT.match(t[start:h[0]])
    if m and ACTOR.search(m[1]) and not re.search(r"[、和与或]|^对于|^当|^如|^在|^向|^对", m[1]):
        return sg.span(t,start+m.start(1),start+m.end(1),m[1])
    return None


def audit_field(t, focus, field, proposed=None, *, required=True):
    """Check a typed claim independently of the model. Unknown evidence never accepts a claim."""
    h = sg.span(t,*focus)
    zone = dec.around(t,h,dec.SMALL)
    expected = None
    if field=="actor":
        v = stated_actor(t,h)
        expected = v[2] if v else None
    elif field=="mode":
        cues = list(MODAL.finditer(t,zone[0],h[0]))
        # Nested conflicting modalities or an intervening negative require review.
        if len(cues)==1 and not re.search("不|未|无",t[cues[0].end():h[0]]):
            expected=next((k for k,x in KIND.items() if cues[0][0] in x),None)
    elif field=="quantity":
        spans=list(NUMBER.finditer(t,zone[0],zone[1]))
        if len(spans)==1:
            expected=spans[0][0].strip()
    elif field=="exception":
        scopes=[m for m in CLOSE.finditer(t) if dec.contains(dec.around(t,h),ctx.span(t,m))]
        if len(scopes)==1:
            expected=scopes[0][1]
    elif field=="exception_target":
        scopes=[m for m in CLOSE.finditer(t) if dec.contains(dec.around(t,h),ctx.span(t,m))]
        if len(scopes)==1:
            gap=t[h[1]:scopes[0].start()]
            if re.fullmatch(r"[^，,；;和与或、（）()]{2,28}",gap) and ACTOR.search(gap):
                expected=gap
    elif field=="join":
        m=re.search(r"(?:下列|以下)(?:情况|情形|条件)(之一|中的任一项)",zone[2])
        if m:
            expected="或"
        elif re.search(r"同时(?:具备|满足|符合)(?:以下|下列)(?:全部)?条件",zone[2]):
            expected="且"
    else:
        raise sg.Invalid("Unknown verifier field")
    if proposed is not None:
        ensure(isinstance(proposed,str) and proposed.strip(),"Proposition must be a nonempty literal")
    if proposed is None:
        state="可省" if not required else "缺项" if expected is not None else "待定"
    elif expected is None:
        state="无据" if field not in ("mode","join") and proposed not in t else "待定"
    else:
        normalize=lambda q: re.sub(r"\s+", "",unicodedata.normalize("NFKC",q))
        state="支持" if normalize(expected)==normalize(proposed) else "反驳"
        if field=="actor" and state=="反驳" and (expected in proposed or proposed in expected):
            state="待定"
    return dict(field=field, focus=h, zone=zone, expected=expected, proposed=proposed,
                result=state, authority="source_diagnostic_only")


def triage(c, card):
    t, e = c["source"]["span"][2], card["event"]
    h = e["focus"]
    reviews = card["review"]
    group, individual = [list(reviews[k].values()) for k in ("group_votes","act_votes")]
    def votes(items):
        return sorted(v["tag"] if v["usable"] else "无效" for v in items)
    before, detail = votes(group), votes(individual)
    diff = any(v in rv.GOOD for v in before) and any(v in rv.BAD for v in detail)
    fields = []
    if len(e["actors"]) <= 1:
        fields.append(audit_field(t,h,"actor",e["actors"][0][2] if e["actors"] else None,
                                  required=not card["subjects"]["topics"]))
    if e["mode"] in KIND:
        fields.append(audit_field(t,h,"mode",e["mode"]))
    if card["conditional"] and e["condition_logic"] in {"或","且"}:
        fields.append(audit_field(t,h,"join",e["condition_logic"]))
    if len(e["exceptions"])==1:
        fields.append(audit_field(t,h,"exception",e["exceptions"][0][2]))
    # A missing named role, a neutral technical topic, and a lost explicit agent are different.
    actor = next((x for x in fields if x["field"]=="actor"),{})
    if e["actors"]:
        role = "contested" if actor.get("result")=="反驳" else "proposed"
    elif card["subjects"]["topics"]:
        role = "object_only"
    elif actor.get("result")=="缺项":
        role = "explicit_gap"
    else:
        role = "no_secure_agent"
    objections = [x for x in fields if x["result"] in rv.BAD]
    if objections:
        route = "source_disagreement"
    elif diff:
        route = "review_disagreement"
    elif any(v in rv.BAD for v in before+detail):
        route = "review_objection"
    elif not before or not detail or any(v in ("待定","无效") for v in before+detail):
        route = "review_incomplete"
    elif card["barriers"] or c["source_warnings"]:
        route = "scope_or_version"
    else:
        route = "awaiting_independent_signoff"
    return dict(route=route, role=role, rule=before, action=detail, disagreement=diff, checks=fields,
                content_revision=bool(card.get("structure_delta") or card.get("changed_fields") or
                                      "post_trial_recheck" in card["barriers"] or card["repairs"]),
                machine_result_only=True, publish=False)


def block_release(data):
    ensure(data.get("authority")=="draft_only" and data.get("issued")==0, "Not a draft archive")
    seen=set()
    for case in data["cases"].values():
        ensure(case.get("released") is False and case.get("reported_status")=="source_only", "Source promoted")
        for x in case["cards"]:
            ensure(x["id"] not in seen and x["status"] in ("needs_review","ready_for_independent_read")
                   and x.get("version_approval") is False and x.get("human_approval") is False and
                   x["triage"].get("publish") is False, "No business publication from machine candidates")
            ensure(x["triage"]==triage(case,x), "Different triage")
            seen.add(x["id"])
    return len(seen)
