"""Second pass on text structure. Retain every excluded or amended occurrence with its reason."""
from copy import deepcopy
import re

import caac_whole_decode as dec
import caac_whole_roles as roles
from caac_whole_tasks import ctx, sg, ensure, ROOT
from caac_whole_align import unique, ROLES
from caac_whole_roles import cut, note, change

OUTPUT = ROOT / "结构复查候选.json"
COMMENT = re.compile(r"(?:^|[\n。；])\s*(【(?:监管要点|监察要点|条文解读|解读|编者注|条文说明|释义|参考说明|案例分析)】)")
GOAL = re.compile(r"(?:[，,；;]\s*|^)(以(?:确保|保证|便于|实现|达到|满足|提高|减少|避免|防止)|"
                  r"以便|目的是|旨在|从而|用于)([^。；;\n：:]{0,95})([：:]?)")
NORMATIVE = re.compile(r"应当|必须|不得|不准|可以|严禁|应予")
OBJECT = re.compile(r"(?:设备|部件|设施|装置|产品|布局|特性|机器|发动机|显示器|跑道|记录结果|性能|高度|数量|表格|"
                    r"测量值|位置|功能|系统|数据|计划|手册|文件|安全带|出口|通道|楼梯|车道|机翼|仪表|探测器)$")
LOCATION = re.compile(r"(?:大厅|楼内|区域|走廊|场地|地带|通道|场所|站坪|航站楼|候机厅|车间|站台|机房|入口处|房间)$")
DESCRIPTIVE = re.compile(r"^(?:用于|旨在|为了|用来|是指|指的是|解释为|属于|取决于)")
VERB = re.compile(r"接收|处理|审核|提交|报告|报送|登记|记录|归档|核验|通知|保存|收集|检查|分析|维护|保管|"
                  r"办理|开展|组织|实施|执行|编制|制定|公布|落实|更新|审查|监督|复核|跟踪|核实|核查|发放|上报|管理")
DELEGATE = re.compile(r"(安排|委托|指定|指派|授权)([^，,。：:；;\n]{1,24}?)(负责|专门负责|具体负责)")
ACTOR_KIND = re.compile(r"(?:专人|人员|负责人|工作人员|机构|部门|单位|管理局|公司|申请人|代表|代理人|中心|企业|管理者)$")
ADV = re.compile(r"^(完全|彻底|负责|依法|主动|认真|及时|全面|积极|按期|立即)([\u4e00-\u9fff]{2,8})$")
FREQUENCY = re.compile(r"每(?:小时|周|天|日|月|年|季度|半年|学期)")
META = re.compile(r"^(?:按(?:照)?要求|按规定|依照规定|按照有关规定|按有关规定)$")


def zones(c):
    t = c["T"]["span"][2]
    blocked, checks = [], []
    if src := COMMENT.search(t):
        blocked.append(dict(kind="commentary", span=cut(t, src.start(1), len(t)), marker=ctx.span(t, src, 1)))
    for m in GOAL.finditer(t):
        if NORMATIVE.search(m[2]):
            continue
        b = m.end()
        if m[3]:
            g = next((g for g in c["groups"] if b < g["members"][0][0] and re.fullmatch(
                r"\s*[（(][一1１aA][）)]\s*", t[b:g["members"][0][0]])), None)
            if g and not any(NORMATIVE.search(v[2]) for v in g["members"]):
                b = g["members"][-1][1]
        blocked.append(dict(kind="purpose_or_result", span=cut(t, m.start(1), b), marker=ctx.span(t, m, 1)))
    stack = []
    for i, char in enumerate(t):
        if char in "(（":
            stack.append(i)
        if char in ")）":
            if stack:
                stack.pop()
            else:
                checks.append(dict(reason="unmatched_closing", token=cut(t, i, i+1)))
    for i in stack:
        checks.append(dict(reason="unmatched_opening", token=cut(t, i, i+1)))
    if re.search(r"(?:手册|参考(?:资料|学习资料)|征求意见稿|学习材料)", c["T"]["title"]):
        checks.append(dict(reason="document_genre", token=None))
    if re.match(r"第[0-9０-９.．]+\s*条(?:规定|例\(|例（|[，,、。)）])", t):
        checks.append(dict(reason="possible_embedded_reference", token=None))
    return blocked, checks


def disposition(card, excluded):
    e = card["event"]
    h = e["focus"]
    for region in excluded:
        if dec.contains(region["span"], h):
            return region["kind"]
    if DESCRIPTIVE.match(h[2]) and not e["cue"]:
        return "explanatory_use"
    if (e["mode"] == "标准" and not e["cue"] and any(re.search(r"制度|类别|分为", b[2])
                                                        for b in card["bodies"])):
        return "regime_description"
    return None


def subject_guard(t, card):
    e, h = card["event"], card["event"]["focus"]
    keep = []
    for v in e["actors"]:
        a, b, q = v
        if (OBJECT.search(q) or LOCATION.search(q)) and not ACTOR_KIND.search(q):
            note(card, "location" if LOCATION.search(q) else "technical_topic", v)
            card["subjects"]["topics"] = unique(card["subjects"]["topics"] + [v])
            change(card, "no_organizational_actor", True)
            # A duration preceding a passive technical object can be an actual trigger.
            m = re.match(r"([^，。；;]{1,24}?(?:试验|运行|维修|测试|检查|飞行|作业)(?:结束)?(?:后|前))的", q)
            if m and dec.contains(dec.around(t, h, dec.SMALL), v):
                e["conditions"] = unique(e["conditions"] + [cut(t, a+m.start(1), a+m.end(1))])
        else:
            keep.append(v)
    e["actors"] = keep
    if not keep and not card["subjects"]["topics"]:
        change(card, "actor_unresolved", True)
    card["subjects"]["resolved"] = keep


def technical_scope(t, card):
    e = card["event"]
    h = e["focus"]
    # Retain every qualifier, but distinguish embedded objects, role modifiers and deadlines.
    for field in ("conditions", "times", "recipients"):
        keep = []
        for v in e[field]:
            a, b, q = v
            embedded = None
            if field == "conditions":
                if META.fullmatch(q):
                    embedded = "source_basis"
                elif q.startswith("除") and q.endswith("外") and re.search(r"增加|补充|另行|还应", t[b:h[1]]):
                    embedded = "additional_to"
                elif re.search(r"规定的|规定，或", q) and q.endswith(("部分", "科目", "程序", "动作", "内容")):
                    embedded = "affected_content"
                elif q.endswith(("相呼应", "相对应", "相衔接", "相一致")):
                    embedded = "cross_reference_note"
                elif q.endswith(("部件", "设施", "装置", "机器", "设备")) and t[max(0, a-1):a] in ("将", "把"):
                    embedded = "object_qualifier"
                elif not e["actors"] and h[0] > b and not dec.contains(dec.around(t,h,dec.SMALL), v) and (
                        re.match(r"根据", q) and len(re.findall(r"[，,]", t[b:h[0]])) >= 2
                        and re.search(r"[，,][^，,]{1,12}(?:应当|必须|应)", t[b:h[0]])):
                    embedded = "condition_extent_pending"
                    change(card, "condition_extent_pending", True)
            elif field == "times":
                if META.fullmatch(q):
                    embedded = "source_basis"
                elif v[0] > h[1] and re.search(r"是否|能够|满足|在.{0,12}过程中|限制范围|范围内", t[h[1]:min(len(t),b+10)]):
                    embedded = "embedded_time"
            elif field == "recipients" and h[2] in ("满足", "符合", "遵守") and t[b:].startswith(
                    ("相关", "的", "规定", "发布", "制定", "颁布")):
                embedded = "source_issuer"
            if embedded:
                note(card, embedded, v)
            else:
                keep.append(v)
        e[field] = keep
    local = dec.around(t, h, dec.SMALL)
    for v in card["amounts"]:
        if (v["kind"] == "frequency" and FREQUENCY.fullmatch(v["span"][2])
                and v["scope"] not in ("condition", "embedded_organizer") and dec.contains(local, v["span"])
                and v["span"][1] <= h[0]):
            e["times"] = unique(e["times"] + [v["span"]])
    for b in card["bodies"]:
        if not dec.contains(b, h):
            continue
        # Conditions of applicability can be embedded in a permission; leave other regulatory
        # bases (according to article X) as sources, not factual tests.
        for m in re.finditer(r"根据[^，。；,\n]{0,15}?(?:适用情况|实际情况|具体情况|需要)(?=按照|依据|予以|选择|决定)", b[2]):
            p = cut(t,b[0]+m.start(),b[0]+m.end())
            if not any(dec.overlaps(x,p) for x in e["conditions"]):
                e["conditions"].append(p)


def shift(t, card):
    e = card["event"]
    old = e["focus"]
    m = ADV.fullmatch(old[2])
    if m and not (m[1] == "负责" and m[2] in ("人", "部门", "单位", "组织者")):
        e["focus"] = cut(t, old[0]+m.start(2), old[1])
        note(card, "predicate_qualifier", cut(t, old[0], old[0]+m.start(2)))
        change(card, "verb_head")
    if not card["bodies"] and e["cue"] and dec.contains(old, e["cue"]):
        card["bodies"] = [old]
        change(card, "partial_body_only", True)


def subordinate(t, card, span, actor, mode, relation, cond=None, times=None, docs=None):
    """A subordinate clause has no inherited positive vote. It cannot be published alone."""
    focus = sg.span(t, *span)
    key = "child-" + sg.digest(sg.pack([card["source"],card["id"],focus,relation]))[:24]
    owners = [actor] if actor else []
    e = dict(focus=focus, kind="要求", mode=mode, cue=card["event"]["cue"], action_logic="单",
             condition_logic="未知", actors=owners, conditions=cond or [], recipients=[],
             times=times or [], materials=docs or [], exceptions=[])
    return dict(id=key, source=card["source"], event=e, parent=card["id"], dependence=relation,
                sentence=dec.around(t, focus), bodies=[focus], origin=dict(current=[], previous=[]),
                subjects=dict(owners=owners, topics=[], proposed=[], resolved=owners, changes=[], problems=[],
                              basis=[dict(type=relation, span=actor)] if actor else []),
                embedded=[], lists=[], conditional=None, exceptions=[], coreference=[], supplemental=[],
                evidence_issues=[], num=[], amounts=[], object_options=[], flags=["dependent_scope_unreviewed"],
                repairs=[relation], changed_fields={}, barriers=["semantic_flags", "review_absent"],
                human_approval=False, version_approval=False, status="needs_review",
                blind=dict(status="no_match", ids=[], fields={}),
                review=dict(rule=[], act=[], group_votes={}, act_votes={}),
                scope=dict(outer=[], parent=None, within=e["conditions"], join=e["condition_logic"]))


def delegates(t, card):
    e, h = card["event"], card["event"]["focus"]
    limit = dec.around(t, h)[1]
    # Dots in an attached URL do not end the assignment. Use the literal grounded body as ceiling.
    covering = [b for b in card["bodies"] if dec.contains(b, h) and not re.search("[。；;\n]", b[2])]
    if covering:
        limit = max(limit, max(b[1] for b in covering))
    m = DELEGATE.match(t, h[0], limit)
    if not m or not ACTOR_KIND.search(m[2]):
        return []
    party = ctx.span(t, m, 2)
    tail = t[m.end():limit]
    if re.search(r"不(?:得|应|再)|禁止|无需|除外|未经|则|可以|可由|[，,；;：:]", tail):
        change(card, "delegation_scope_unclear", True)
        return []
    # Ignore verbs inside a title or a parenthesized locator.
    masked = re.sub(r"《[^》]+》|[“（(][^”）)]+[”）)]", lambda x: " " * len(x[0]), tail)
    verbs = list(VERB.finditer(masked))
    if not verbs or verbs[0].start() > 66 or any(
            not re.fullmatch(r"和|并|并且|以及|、|及", masked[a.end():b.start()]) for a,b in zip(verbs,verbs[1:])):
        change(card, "delegation_scope_unclear", True)
        return []
    hd = [cut(t, m.end()+x.start(), m.end()+x.end()) for x in verbs]
    span = cut(t, m.start(), limit)
    subdocs = [ctx.span(t,x) for x in re.finditer(r"《[^》]{2,70}》",t) if hd[-1][1] <= x.start() < limit]
    subtimes = [v for v in e["times"] if m.end() <= v[0] < hd[0][0]]
    children = [subordinate(t, card, p, party, "承接", "assigned_task", times=subtimes, docs=subdocs) for p in hd]
    for child in children:
        child["bodies"] = [span]
        child["event"]["action_logic"] = "且" if len(children) > 1 else "单"
        note(child, "delegation_marker", ctx.span(t, m, 3))
    note(card, "assignment_target", party, target_ids=[x["id"] for x in children])
    e["times"] = [x for x in e["times"] if x not in subtimes]
    e["materials"] = [x for x in e["materials"] if x[0] < m.end()]
    change(card, "delegation_split")
    return children


def coordinated(t, card, primary_stop):
    e, h = card["event"], card["event"]["focus"]
    if h[2] not in {"协调", "组织", "督促", "要求", "通知"}:
        return []
    end = min(primary_stop, dec.around(t, h)[1])
    m = re.match(r"([^，。；,;\n]{2,18}?(?:部门|单位|机构|人员|企业|组织|公司))"
                 r"(?:按照|依据|根据)([^，。；,;\n]{2,32}?)(开展|实施|办理|组织|执行|进行)(?!的)", t[h[1]:end])
    if not m or not m[2].endswith(("规定", "要求", "办法", "标准", "程序", "规范", "方案")):
        return []
    target, focal = [cut(t, h[1]+m.start(i), h[1]+m.end(i)) for i in (1, 3)]
    other = subordinate(t,card,focal,target,"承接","coordinated_activity",cond=e["conditions"])
    other["bodies"] = [dec.around(t,focal,dec.SMALL)]
    note(card, "coordination_target", target, target_ids=[other["id"]])
    # The comma after a coordinated activity does not by itself resolve which actor continues.
    return [other]


def recover_repeated(t, c, parent, stop, held, primary):
    """A lost action can be reanchored only if the isolated normative zone is unique."""
    children = []
    linked = {gid for gid in parent["review"]["rule"]}
    for item in held:
        if item["type"] != "unanchored_action" or item["act"].split("/")[0] not in linked:
            continue
        if not stop < len(t):
            continue
        seq = [a for g in c["groups"] for a in g["actions"] if a["act"] == item["act"]]
        if len(seq) != 1 or not primary:
            continue
        # Require both original ambiguous strings. An unrelated word in the commentary
        # is never a source from which to generate an action in the normative zone.
        original = [a for r in primary["rules"] for a in r["acts"] if a["id"] == item["act"]]
        if len(original) != 1:
            continue
        fields = {e["field"]: e["raw"] for e in original[0]["issues"] if
                  e["code"] == "ambiguous" and isinstance(e["raw"], str)}
        if not all(fields.get(k) for k in ("b", "h")) or fields["h"] not in fields["b"]:
            continue
        start, end = parent["event"]["focus"][1], min(stop, parent["sentence"][1])
        bodies = dec.pieces(t[:stop], fields["b"])
        if len(bodies) != 1 or bodies[0][1] > end:
            continue
        matches = [q for q in dec.pieces(t[:stop], fields["h"]) if start < q[0] < end and
                   t[q[0]-1:q[0]] in ("，", ",") and dec.contains(bodies[0], q)]
        if len(matches) != 1:
            continue
        focus = matches[0]
        if not re.fullmatch(r"提出|制定|报告|提交|报送|开展|实施|记录|处理|检查", focus[2]):
            continue
        segment = dec.around(t, focus, dec.SMALL)
        docs = []
        if segment[1] > focus[1]:
            obj = cut(t, focus[1], segment[1])
            if roles.is_doc(obj):
                docs = [obj]
        child = subordinate(t, parent, focus, None, "承接", "normative_tail", cond=parent["event"]["conditions"], docs=docs)
        child["bodies"] = [segment]
        child["flags"].append("actor_unresolved")
        child["origin"]["repeated_candidate"] = item["act"]
        children.append(child)
    return children


def process(c, typed, primary=None):
    t = c["T"]["span"][2]
    excluded, issues = zones(c)
    source, out = deepcopy(typed), []
    secondary, detached = [], []
    stop = next((x["span"][0] for x in excluded if x["kind"] == "commentary"), len(t))
    for card in source["cards"]:
        why = disposition(card, excluded)
        if why:
            detached.append(dict(reason=why, original=card))
            continue
        before = deepcopy(card["event"])
        shift(t, card)
        subject_guard(t, card)
        technical_scope(t, card)
        children = delegates(t, card) + coordinated(t, card, stop)
        children.extend(recover_repeated(t, source, card, stop, source["held"], primary))
        secondary.extend(children)
        if children:
            card["child_ids"] = [x["id"] for x in children]
            change(card, "embedded_clause_review", True)
        if issues or excluded:
            change(card, "source_zone_review", True)
        e = card["event"]
        card["scope"]["within"] = e["conditions"]
        card["structure_delta"] = {k: dict(before=v, after=e[k]) for k, v in before.items() if v != e[k]}
        if card["structure_delta"] or children:
            card["barriers"] = sorted(set(card["barriers"]) | {"structural_revision_unreviewed"})
        if card["flags"]:
            card["barriers"] = sorted(set(card["barriers"]) | {"semantic_flags"})
        if card["barriers"]:
            card["status"] = "needs_review"
        roles.refresh_disagreements(card)
        out.append(card)
    present = {tuple(e["event"]["focus"]):e for e in out}
    redirects = {}
    for child in secondary:
        key = tuple(child["event"]["focus"])
        if key in present:
            existing = present[key]
            note(existing, "additional_parent", child["event"]["focus"], parent=child["parent"])
            redirects[child["id"]] = existing["id"]
            continue
        present[key] = child
        out.append(child)
    for x in out:
        for q in [x] + x["embedded"]:
            for field in ("child_ids", "target_ids"):
                if field in q:
                    q[field] = list(dict.fromkeys(redirects.get(key, key) for key in q[field]))
    source.update(zones=excluded, source_warnings=issues, detached=detached,
                  cards=sorted(out, key=lambda r:r["event"]["focus"]))
    return source


def process_all(cases, data, primary=None):
    return {sid:process(c, data[sid], (primary or {}).get(sid)) for sid,c in cases.items()}
