"""Typed projection. A role moved out of a core field survives in the evidence graph."""
from copy import deepcopy
import re

import caac_whole_fuse as fu
import caac_whole_scope as scope
from caac_whole_align import unique
from caac_whole_tasks import ctx, ensure, sg, ROOT
from caac_whole_decode import around, contains, overlaps, SMALL, END, BLOCK

BASE_SHA = "114ae416a8cc59630974655f935188046f174be35bb6482f439442df07cc226d"
TYPED = ROOT / "带作用范围的业务规则.json"
DOC_NOUN = re.compile(
    r"(?:材料|资料|报告(?:书)?|凭证|文件|证书|证件|执照|许可证|资格证|合格证|批复|批件|"
    r"申请书|批准函|证明(?:书)?|委托书|名单|手册|清单|表格|申请表|确认表|记录表|成绩单|"
    r"照片|合同|协议|方案|台账|档案|单据|发票|承诺书|明细表|检验单|通知书|计划书)(?:》)?$")
DOC_PREFIX = re.compile(r"^(?:关于|根据|按照|依据|参照|违反|使用|实施)")
OWNERS = re.compile(r"人员|个人|企业|单位|组织|机构|部门|管理局|政府|负责人|公司|用户|申请人|持有人|运营人|法人|机场")
AMBIENT = re.compile(r"(?:根据|结合)[^，,；;。:\n]{1,28}?(?:情况|实际|需要|条件|要求|风险)(?=，|,|[配确选定设开展制定实])")
DIRECTION = re.compile(r"(?:对|向|至|与|由|到|给)$")
ORDINARY = re.compile(r"(?:向|告知|提交|报送|发送|颁发|报告|通知|抄送|移交|交付|提供|寄送|分发|宣传|通报|返还|给付|发放|交给)")
DUE = {"within", "before_window", "before_offset", "after_offset", "deadline"}
TIME_LIMIT = re.compile(r"^在?[^，。；]{0,20}(?:内|前|后|分钟|小时|日|天|年|月)$")
SUBJECT_PREFIX = re.compile(r"(?:多个|所有|各个|全体|全部|各|任何|每个|每名)$")
SEPARATOR = re.compile(r"或者|以及|、|，|和|及|或|与")
TOKENS = re.compile(r"[(（](?:如有|如适用|如(?:有)?需要|必要时)[）)]$")


def note(card, code, span, **details):
    x = dict(type=code, mention=span, **details)
    if x not in card["embedded"]:
        card["embedded"].append(x)


def change(card, name, flag=False):
    key = "flags" if flag else "repairs"
    if name not in card[key]:
        card[key].append(name)


def cut(t, start, stop):
    return sg.span(t, start, stop, t[start:stop])


def split(v, t, pattern=SEPARATOR):
    a, b, _ = v
    start, out = a, []
    for m in pattern.finditer(t, a, b):
        if m.start() == start:
            return [v]
        out.append(cut(t, start, m.start()))
        start = m.end()
    if start == b:
        return [v]
    out.append(cut(t, start, b))
    return out


def is_doc(v):
    return bool(DOC_NOUN.search(v[2]) and not DOC_PREFIX.search(v[2]) and len(v[2]) <= 52)


def pieces_of_document(t, v, card):
    a, b, q = v
    if m := TOKENS.search(q):
        b = a + m.start()
        if a >= b:
            return []
        v = cut(t, a, b)
    if re.search(r"(?:材料|资料|报告|文件|证书|合同)的(?:完整性|真实性|准确性|有效性|内容)$", q):
        note(card, "quality_attribute", v)
        return [cut(t, a, a+q.rfind("的"))]
    # Do not split a quoted title or a shared suffix such as 理论考试、实践考试合格成绩单.
    if q.startswith("《") and q.endswith("》"):
        return [v] if is_doc(v) else []
    items = split(v, t)
    if len(items) > 1 and all(is_doc(x) for x in items):
        note(card, "document_coordination", v, parts=items,
             logic="choice_or_mixed" if "或" in q else "coordinated")
        return items
    if any(x[2] in ("规定", "规则", "办法", "要求") for x in items):
        return []
    return [v] if is_doc(v) else []


def material_types(t, card):
    e, h = card["event"], card["event"]["focus"]
    result = []
    for v in e["materials"]:
        if any(contains(cond, v) for cond in e["conditions"]):
            note(card, "condition_object", v)
            continue
        if h[2] in ("开展", "组织", "举行", "参与", "参加", "接受") and not re.search(
                r"材料|报告|凭证|证书|表格|申请书|文件|清单|名单|档案", v[2]):
            note(card, "activity_object", v)
            continue
        vv = pieces_of_document(t, v, card)
        if vv:
            result.extend(vv)
        else:
            note(card, "normative_basis" if re.search(r"本规则|规定|规范|《|办法|依据", v[2]) else "business_object", v)
    for v in card["subjects"]["topics"]:
        if is_doc(v):
            result.append(v)
    # A bound verb and document may be present only in the grounded body.
    if re.fullmatch("收回|签发|吊销|返还|颁发|提交|报送|发放|出具|制作", h[2]):
        for body in card["bodies"]:
            if h[0] == body[0] and h[1] < body[1]:
                obj = cut(t, h[1], body[1])
                if is_doc(obj) and not any(overlaps(obj, p) for p in result) and not re.search(
                        r"[、，或及与和]|下列|以下|如下", obj[2]):
                    result.append(obj)
                    change(card, "document_from_body")
    if any(x["kind"] == "minimum_contents" for x in card["lists"]):
        a = around(t, h)[0]
        if m := re.search(r"([^，；。\n]{0,10}?(?:合同|协议|文件|报告))中(?:应|必须)", t[a:h[0]]):
            result.append(cut(t, a+m.start(1), a+m.end(1)))
    if unique(result) != e["materials"]:
        change(card, "material_types")
    e["materials"] = unique(result)


def parties(t, card):
    e, h = card["event"], card["event"]["focus"]
    recipients = []
    for v in e["recipients"]:
        if re.search(r"服务器|网站|系统|电子平台|数据库|邮箱|客户端|地址|网址|终端$", v[2]):
            note(card, "delivery_endpoint", v)
        elif e["kind"] == "后果":
            recipients.append(v)
        elif re.match(r"签订|订立|协商|配合|协调|合作|会同", h[2]) or t[max(0,v[0]-1):v[0]] == "与":
            note(card, "counterparty", v)
        elif h[2] in {"实施", "开展", "组织", "安排", "培训", "考核"}:
            note(card, "activity_participant", v)
        elif not any(contains(body, v) for body in card["bodies"]) and not re.search(
                r"告知|发送|送达|颁发|处罚|提交|报送|通知|配发", h[2]) and not (
                contains(around(t,h,SMALL), v) and DIRECTION.search(t[:v[0]])):
            note(card, "indirect_target", v)
            change(card, "indirect_target_review", True)
        else:
            recipients.append(v)
    if recipients != e["recipients"]:
        change(card, "participant_types")
    e["recipients"] = recipients


def subjects(t, card, earlier):
    e, h = card["event"], card["event"]["focus"]
    owners = []
    part = around(t, h)
    for v in e["actors"]:
        if len(e["actors"]) == 1 and v[2] in ("运行人", "单位", "人员", "驾驶员", "申请人", "运营人"):
            if m := SUBJECT_PREFIX.search(t[:v[0]]):
                v = cut(t, m.start(), v[1])
                change(card, "actor_quantifier")
        vals = split(v, t, re.compile("或者|以及|和|及|与"))
        if len(vals) > 1 and all(OWNERS.search(p[2]) for p in vals) and all(
                len(x[2]) > 1 for x in vals):
            note(card, "actor_set", v, parts=vals, logic="any" if "或者" in v[2] else "coordinated")
            owners.extend(vals)
            change(card, "actor_members")
        else:
            owners.append(v)
    if "unconfirmed_carry" in card["subjects"]["problems"] and not owners and earlier:
        prev = earlier[-1]
        ref = prev["event"]
        if (ref["actors"] == card["subjects"]["proposed"] and ref["mode"] == e["mode"]
                and ref["mode"] == "禁" and ref["cue"] and e["cue"]
                and ref["cue"][2] in fu.NEG and e["cue"][2] in fu.NEG and
                around(t, ref["focus"]) == part and ref["focus"][1] < e["cue"][0] and
                re.fullmatch(r"[，,]", t[e["cue"][0]-1:e["cue"][0]]) and
                any(b["type"] == "parallel_sentence" for b in prev["subjects"]["basis"])):
            owners = ref["actors"]
            for v in owners:
                card["subjects"]["basis"].append(dict(type="shared_prohibition", span=v,
                                                      trigger=e["cue"], preceding=prev["id"]))
            card["flags"] = [f for f in card["flags"] if f not in {"actor_unresolved", "unconfirmed_carry"}]
            change(card, "parallel_prohibition")
            change(card, "carry_needs_review", True)
    if owners and re.fullmatch(r"不少于|不超过|不得少于|不低于|至少", h[2]) and not any(
            contains(around(t, h, SMALL), v) for v in owners):
        for v in owners:
            note(card, "governing_actor_candidate", v)
        owners = []
        change(card, "quantity_describes_activity")
    e["actors"] = unique(owners)
    card["subjects"]["resolved"] = e["actors"]


def times(t, card):
    e, h = card["event"], card["event"]["focus"]
    keep, fixed = [], []
    for x in card["amounts"]:
        v = x["span"]
        if any(y["type"] == "organization_frequency" and overlaps(v, y["mention"]) for y in card["embedded"]):
            x["scope"] = "embedded_organizer"
            change(card, "frequency_on_organizer")
        if x["scope"] in ("embedded_organizer", "condition"):
            continue
        if x["kind"] in DUE:
            fixed.append(v)
        if x["kind"] == "frequency" and x["period"]:
            n = x["period"]["span"]
            if t[n[0]-1:n[0]] == "每":
                fixed.append(cut(t, n[0]-1, n[1]))
    for v in e["times"]:
        if any(overlaps(x, v) for x in fixed):
            continue
        if any(x["kind"] == "frequency" and contains(x["span"], v) for x in card["amounts"]):
            note(card, "frequency_piece", v)
        elif v[2] in ("年度", "季度", "月度", "每日") and v[0] >= h[1] and re.match(
                r"[^，。；]{0,12}(计划|报告|安排|清单)", t[v[1]:]):
            note(card, "document_period", v)
        elif v[2] == "限期":
            note(card, "unspecified_deadline", v)
        elif not contains(around(t, h, SMALL), v) and not any(contains(body, v) for body in card["bodies"]):
            if re.match(r"直至|截至|到.+(?:为止|终止)|至.+(?:为止|结束)", v[2]) and contains(around(t,h), v):
                keep.append(v)
            else:
                note(card, "nonlocal_time", v)
        else:
            keep.append(v)
    result = unique(keep + fixed)
    if result != e["times"]:
        change(card, "time_scope")
    e["times"] = result


def conditions(t, card, earlier):
    e, h = card["event"], card["event"]["focus"]
    original, result, outer, parent = e["conditions"], [], [], None
    for v in original:
        a, b, q = v
        if v in e["actors"]:
            note(card, "actor_qualification", v)
            continue
        if card["conditional"] and v in card["conditional"]["members"]:
            result.append(v)
            continue
        if any(contains(x, v) for x in e["actors"]):
            note(card, "actor_modifier", v)
            continue
        if (e["mode"] == "可" and v[1] <= around(t, h)[0] and any(
                x["link"] == "preceding_nominal" for x in card["coreference"])):
            note(card, "previous_sentence_condition", v)
            change(card, "prior_condition_unconfirmed", True)
            continue
        if re.match(r".*可能不(?:涉及|包含|适用)", q) and any(
                re.match(r"(?:若|如|当|一旦)", x[2]) for x in original) and not overlaps(v, h):
            note(card, "descriptive_context", v)
            change(card, "descriptive_condition_removed")
            continue
        for actor in e["actors"]:
            if a == actor[0] and actor[1] < b and re.fullmatch(
                    r"[\u4e00-\u9fff]{1,6}(?:期间|前|后|中|时)", t[actor[1]:b]):
                a = actor[1]
        if t[max(0, a-2):a] == "对于":
            a -= 2
        elif t[a-1:a] == "在" and re.search(r"(?:中|后|前|时|期间|下)$", q):
            a -= 1
        if t[b:b+1] == "的" and t[b+1:b+2] in ("，", ","):
            b += 1
        if e["kind"] == "后果" and t[a:b].startswith(("违反", "未按", "未经")):
            for v2 in e["recipients"]:
                if v2[1] == a:
                    a = v2[0]
        if t[a:b].endswith("的") and t[b:b+1] in ("，", ",") and e["actors"] and (
                t[b+1:].startswith(("应当", "必须", "不得", "可以"))):
            for actor in e["actors"]:
                if actor[1] == a:
                    a = actor[0]
        result.append(cut(t, a, b))
    if card["conditional"]:
        outer.extend(card["conditional"]["outer"])
    # A leading qualification can govern every numbered duty even when a list spans full stops.
    head = next((x for x in card["subjects"]["basis"] if x["type"] == "list_header"), None)
    if head:
        tail = t.find("：", head["trigger"][1], h[0])
        if tail < 0:
            tail = t.find(":", head["trigger"][1], h[0])
        if tail >= 0:
            outer.extend(ctx.span(t, m) for m in AMBIENT.finditer(t, head["trigger"][1], tail))
    local = around(t, h)
    if h[0] > local[0]:
        # No scope transfer through an intervening action or a second subject.
        left = max([local[0]] + [p["event"]["focus"][1] for p in earlier
                                  if contains(local, p["event"]["focus"])])
        for m in AMBIENT.finditer(t, left, min(local[1], h[0]+1)):
            if m.end() <= h[0] and not any(overlaps(ctx.span(t, m), x) for x in result):
                result.append(ctx.span(t, m))
    if e["kind"] == "后果" and result:
        for prev in reversed(earlier):
            pe = prev["event"]
            if (pe["kind"] != "后果" or pe["actors"] != e["actors"] or not pe["actors"] or
                    not contains(around(t, h, BLOCK), pe["focus"])):
                break
            if pe["conditions"] and any(re.search(r"违反|未按|未经", v[2]) for v in pe["conditions"]):
                if not any(overlaps(x, y) for x in pe["conditions"] for y in result) and (
                        re.search(r"[；;]", t[pe["focus"][1]:h[0]]) and
                        all(re.match(r"逾期|情节|造成|拒不|再次|仍不", x[2]) for x in result)):
                    parent = dict(id=prev["id"], conditions=pe["conditions"], state="review")
                    change(card, "parent_branch_candidate")
                    change(card, "parent_branch_scope", True)
                break
    result, outer = unique(result), unique(outer)
    if result != original or outer:
        change(card, "condition_boundaries")
    card["scope"] = dict(outer=outer, parent=parent, within=result, join=e["condition_logic"])
    e["conditions"] = result


def refresh_disagreements(card):
    """Do not leave comparison badges calculated on the pre-projection role sets."""
    cmp = card["blind"]
    for role, obj in cmp["fields"].items():
        left, right = card["event"][role], obj["blind"]
        obj["before"] = obj["status"]
        if left == right:
            obj["status"] = "same" if left else "neither"
        elif not left:
            obj["status"] = "blind_only"
        elif not right:
            obj["status"] = "draft_only"
        elif (all(any(overlaps(a, b) for b in right) for a in left)
              and all(any(overlaps(a, b) for a in left) for b in right)):
            obj["status"] = "boundary"
        else:
            obj["status"] = "different"


def retype(clause):
    result = deepcopy(clause)
    t = result["source"]["span"][2]
    earlier = []
    for card in result["cards"]:
        original = deepcopy(card["event"])
        subjects(t, card, earlier)
        conditions(t, card, earlier)
        material_types(t, card)
        parties(t, card)
        times(t, card)
        refresh_disagreements(card)
        card["changed_fields"] = {k: dict(before=v, after=card["event"][k]) for k, v in original.items()
                                  if v != card["event"][k]}
        card["repairs"], card["flags"] = sorted(set(card["repairs"])), sorted(set(card["flags"]))
        card["barriers"] = fu.authorization_barriers(card)
        if card["changed_fields"]:
            card["barriers"] = sorted(set(card["barriers"]) | {"projected_fields_need_new_review"})
        card["status"] = "needs_review" if card["barriers"] else "ready_for_independent_read"
        earlier.append(card)
    return result


def generate(initial):
    return dict(initial, version="whole-typed-1", cases={k: retype(c) for k, c in initial["cases"].items()})


def replay():
    data, _, _ = fu.rebuild()
    ensure(sg.file_sha(fu.OUT) == BASE_SHA and ctx.read(fu.OUT) == data, "Initial fusion changed")
    return generate(data)


if __name__ == "__main__":
    results = replay()
    sg.save(TYPED, results)
    fu.describe(results)
