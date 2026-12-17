"""Bind approved positions to literal expressions, action sets and condition alternatives."""
import re
import unicodedata

import caac_actions as a
import caac_fact_graph as graph
import caac_prompt_pilot as p

BARRIER = re.compile(r"[。；;：:\n!?！？]|\.(?!\d)")
CLAUSE = re.compile(r"[，,]|" + BARRIER.pattern)
ALTERNATIVE = re.compile(r"(?:[，,]?也可以|或者|或是|亦可|或)")
JOIN = re.compile(r"以及|并且|并|和|与|及|、")
NEG = {"不得", "禁止", "严禁", "不应当", "不应"}
MAY = {"可以", "方可", "有权"}
MUST = {"应当", "应", "须", "必须"}
COMPARE = {"小于": ("lt","gte"), "低于": ("lt","gte"), "少于": ("lt","gte"),
           "超过": ("gt","lte"), "高于": ("gt","lte"), "大于": ("gt","lte"), "多于": ("gt","lte")}
# Search keys only. A shared key must never determine graph identity or legal effect.
CODES = {
    "检查": "INSPECT", "清理": "CLEAN", "提出": "PROPOSE", "提交": "SUBMIT",
    "上报": "REPORT_UP", "报告": "REPORT", "责令": "ORDER", "撤销": "REVOKE",
    "同意撤销": "APPROVE_REVOCATION", "同意变更": "APPROVE_CHANGE", "变更": "CHANGE",
    "托运": "CONSIGN", "收运": "ACCEPT_CARGO", "载运": "CARRY", "承运": "TRANSPORT",
    "编制": "COMPILE", "办理": "PROCESS", "通知": "NOTIFY", "公告": "ANNOUNCE",
    "限制": "RESTRICT", "作": "PERFORM", "做": "PERFORM", "进行": "PERFORM",
    "保存": "SAVE", "保持": "MAINTAIN", "保管": "KEEP", "修订": "REVISE", "停止": "STOP",
    "允许": "ALLOW", "公开": "DISCLOSE", "关闭": "CLOSE", "出具": "ISSUE_DOCUMENT",
    "制定": "FORMULATE", "加强": "STRENGTHEN", "强化": "STRENGTHEN", "去除": "REMOVE",
    "发出": "SEND", "发布": "PUBLISH", "发现": "DETECT", "取消": "CANCEL",
    "受理": "ACCEPT_APPLICATION", "同意": "AGREE", "培训": "TRAIN", "填写": "FILL_IN",
    "处以": "IMPOSE", "处理": "HANDLE", "处置": "HANDLE", "复核": "RECHECK", "存档": "ARCHIVE",
    "归档": "ARCHIVE", "安排": "ARRANGE", "完善": "IMPROVE", "实施": "IMPLEMENT",
    "审批": "EXAMINE_AND_APPROVE", "审查": "EXAMINE", "审核": "REVIEW", "履行": "FULFIL",
    "并处": "IMPOSE_ADDITIONAL", "延长": "EXTEND", "建立": "ESTABLISH", "开放": "OPEN",
    "开放使用": "OPEN_FOR_USE", "录入": "ENTER_DATA", "批准": "APPROVE", "抄送": "COPY_TO",
    "投保": "INSURE", "报": "REPORT", "报送": "REPORT_TO", "拒绝": "REFUSE", "接收": "RECEIVE",
    "提供": "PROVIDE", "搜寻": "SEARCH", "收到": "RECEIVE", "改正": "CORRECT", "整改": "RECTIFY",
    "暂停": "SUSPEND", "更新": "UPDATE", "查明": "ASCERTAIN", "查验": "INSPECT_AND_VERIFY",
    "核准": "AUTHORIZE", "核实": "VERIFY", "核对": "CROSS_CHECK", "核验": "VERIFY", "检测": "TEST",
    "没收": "CONFISCATE", "注销": "DEREGISTER", "清除": "REMOVE", "申请": "APPLY", "留存": "RETAIN",
    "登记": "REGISTER", "监测": "MONITOR", "监督": "SUPERVISE", "督促检查": "OVERSEE_INSPECTION",
    "确定": "DETERMINE", "移交": "HAND_OVER", "移送": "REFER", "签发": "SIGN_AND_ISSUE",
    "签字": "SIGN", "签署": "SIGN", "纠正": "CORRECT", "组织": "ORGANIZE",
    "组织完成": "ORGANIZE_COMPLETION", "组织引导": "ORGANIZE_GUIDANCE", "维修": "REPAIR",
    "维护": "MAINTAIN", "缩短": "SHORTEN", "罚款": "FINE", "联络": "CONTACT", "落实": "IMPLEMENT",
    "要求": "REQUIRE", "记录": "RECORD", "设置": "SET_UP", "评估": "ASSESS", "调查": "INVESTIGATE",
    "达到": "REACH", "送达": "SERVE", "通报": "INFORM", "遵守": "COMPLY", "配备": "EQUIP",
    "配置": "CONFIGURE", "颁发": "GRANT", "颁布": "PROMULGATE", "预警": "WARN",
    **{word: pair[0].upper() for word, pair in COMPARE.items()},
}


def bounds(text, i, pattern):
    lo = max((m.end() for m in pattern.finditer(text, 0, i)), default=0)
    right = pattern.search(text, i)
    return lo, right.start() if right else len(text)


def evidence(seg, x, y):
    if not 0 <= x < y <= len(seg["text"]):
        raise ValueError("Out-of-target action evidence")
    return dict(start=seg["start"]+x, end=seg["start"]+y, text=seg["text"][x:y])


def modal_at(seg, x):
    t = seg["text"]
    lo, _ = bounds(t, x, BARRIER)
    # Do not cross a contrast, an exception or a switch of actor.
    switches = re.compile(r"[，,](?:但(?:是)?|而|另由|改由|由|并由|对[^，,]{1,24}的[，,]|"
                          r"[^，。；]{1,32}的[，,]|(?!向|对|将|并|由|根据)[^，。；]{1,12}(?:机关|管理局|部门|机构|单位|公司|人)(?:视情|另行))")
    lo = max((m.end() for m in switches.finditer(t, lo, x)), default=lo)
    if x and t[x-1] in "不未":
        return evidence(seg, x-1, x)
    hits = list(a.MODAL.finditer(t, lo, x))
    if hits:
        last = hits[-1]
        if not re.search(r"(?:不得|可以|应当).{0,16}的[，,]", t[last.start():x]):
            return evidence(seg, *last.span())
    # Enumerations governed by a heading ending in a modal.
    marks = list(a.ENUM.finditer(t, 0, x))
    if marks:
        lead = t[:marks[0].start()]
        heading = re.search(r"(应当|不得|禁止|可以|必须)(?:履行(?:以下|下列)程序)?[：:]\s*$", lead)
        if heading and not re.search(r"[。！？]", t[marks[0].start():x]):
            return evidence(seg, *heading.span(1))
    return None


def threshold(seg, pos, modal):
    word, x, y = pos["word"], pos["a"], pos["b"]
    if word not in COMPARE:
        return None
    t = seg["text"]
    negative = modal and modal["text"] in NEG | {"不"}
    if negative and modal["end"] != seg["start"] + x:
        return None
    m = re.match(r"\s*(\d+(?:[.．]\d+)?)\s*(千米|公里|米|英尺|万元|元|分钟|小时|个工作日|日|天|年|%|％)(?![/／平方])", t[y:])
    if not m:
        return None
    number = unicodedata.normalize("NFKC", m[1])
    start = modal["start"]-seg["start"] if negative else x
    return dict(source_text=t[start:y+m.end()], operator=COMPARE[word][int(bool(negative))],
                value=float(number) if "." in number else int(number), unit=m[2])


def connector(seg, left, right):
    """Only connect adjacent *actions*. A disjunction inside an object stays inside that object."""
    start, end = left["b"], right["a"]
    if end <= start:
        return None
    between = seg["text"][start:end]
    if BARRIER.search(between) or re.search(r"[，,](?:但|另由|并由|改由|由|若|如果)|后方可|时方可", between):
        return None
    comma = re.search(r"[，,](?:定期|及时|立即|按照[^，,]{1,12}需要)?$", between)
    if comma and not re.search(r"(?:的|时|后|前|除外)$", between[:comma.start()]):
        return evidence(seg, start+comma.start(), start+comma.start()+1)
    # Rightmost connector must introduce the predicate, not be buried in its left object.
    links = list(re.finditer(ALTERNATIVE.pattern+"|"+JOIN.pattern, between))
    for m in reversed(links):
        tail = between[m.end():]
        if len(tail) < 40 and re.fullmatch(
                r"(?:进行|予以|及时|立即|分别|迅速|应当|可以|必须|不得)*(?:[将向由][^，,]{1,32})?", tail):
            return evidence(seg, start+m.start(), start+m.end())
    return None


def describe(seg, pos):
    t, x, y = seg["text"], pos["a"], pos["b"]
    lo, hi = bounds(t, x, CLAUSE)
    modal = modal_at(seg, x)
    begin = x
    if modal and lo <= modal["start"]-seg["start"] < x:
        begin = modal["start"]-seg["start"]
    else:
        # Keep preposed objects and compound predicates together, even when the modal is shared.
        preposed = re.search(r"(?:将|把)[^，,；。]+$|(?:并|和|或者|、)[^，,；。]*$", t[lo:x])
        if preposed:
            begin = lo if preposed[0][0] not in "将把" else lo+preposed.start()
    key = graph.uid("action", seg["doc_version_id"], seg["unit_id"], seg["body_sha256"],
                    seg["start"]+x, seg["start"]+y, pos["branch"])
    d = dict(action_id=key, focus=evidence(seg, x, y), branch=pos["branch"], modal=modal,
             action_text=pos["word"], action_code=CODES.get(pos["word"]), group_ids=[],
             clause=evidence(seg, lo, hi), expression=evidence(seg, begin, hi),
             threshold=threshold(seg, pos, modal), warnings=[])
    if pos["word"] == "责令" and y < hi:
        d["command_content"] = evidence(seg, y, hi)
    if d["threshold"]:
        # Keep the comparator and its baseline together. Do not apply the negation twice.
        d["comparison_basis"] = t[lo:begin]
    return d


def organize(job, positions, items):
    """Build groups over verified normative anchors. Never mix target windows."""
    details, groups = {}, {}
    for key, seg in p.targets(job).items():
        ids = sorted((i for i, pos in enumerate(positions) if pos and pos["target"] == key
                      and items[i]["kind"] in a.NORM), key=lambda i: positions[i]["a"])
        for i in ids:
            details[i] = describe(seg, positions[i])
        def add(members, axis, logic, links, alternatives=None):
            keys = [details[i]["action_id"] for i in members]
            gid = graph.uid("group", axis, keys, logic, links, alternatives)
            groups[gid] = dict(group_id=gid, axis=axis, logic=logic, members=keys,
                               connectors=links, alternatives=alternatives or [])
            for i in members:
                details[i]["group_ids"].append(gid)
                if logic == "unresolved":
                    details[i]["warnings"].append("ambiguous_logic")
        for start, end, terms in a.list_ranges(seg["text"]):
            governed = [i for i in ids if start <= positions[i]["a"] < end]
            if governed:
                certain = all(seg["text"][x:y].endswith(("的", "时")) for x,y in terms)
                add(governed, "conditions", "any" if certain else "unresolved",
                    [evidence(seg, start, end)], [evidence(seg, x, y) for x,y in terms])

        by_position = {}
        for i in ids:
            if positions[i]["branch"]:
                by_position.setdefault(positions[i]["a"], []).append(i)
        for members in by_position.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda i: positions[i]["branch"][0])
            branches = [positions[i]["branch"] for i in members]
            terms = [evidence(seg, x-seg["start"], y-seg["start"]) for x,y in branches]
            links = [evidence(seg, u[1]-seg["start"], v[0]-seg["start"])
                     for u, v in zip(branches, branches[1:]) if u[1] < v[0]]
            certain = len(links) == len(members)-1 and all(ALTERNATIVE.fullmatch(t["text"]) for t in links)
            forbid = all((details[i]["modal"] or {}).get("text") in NEG for i in members)
            logic = ("forbid_each" if forbid else "any") if certain else "unresolved"
            add(members, "actions", logic, links, terms)

        def flush(chain, links):
            if len(chain) < 2:
                return
            operators = {(details[i]["modal"] or {}).get("text") for i in chain}
            choices = [bool(ALTERNATIVE.fullmatch(link["text"])) for link in links]
            mixed = any(choices) and any(not c and link["text"] != "、" for c, link in zip(choices, links))
            if any("或者" in seg["text"][positions[j]["b"]:link["start"]-seg["start"]]
                   for j, link in zip(chain, links)):
                mixed = True
            if operators <= NEG:
                logic = "forbid_each"
            elif mixed or (operators & NEG and not operators <= NEG) or (operators & MUST and operators & MAY):
                logic = "unresolved"
            elif any(choices):
                logic = "any"
            elif operators <= MAY:
                logic = "permitted"
            else:
                logic = "all"
            add(chain, "actions", logic, links)

        chain, links = [], []
        for i in ids:
            link = connector(seg, positions[chain[-1]], positions[i]) if chain else None
            if chain and not link:
                flush(chain, links)
                chain, links = [], []
            if link:
                links.append(link)
            chain.append(i)
        flush(chain, links)
    return details, groups


def conflicts(job, positions, items):
    """Before enrichment, send contradictory modal scopes to the one review slot."""
    details, groups = organize(job, positions, items)
    by_id = {d["action_id"]: d for d in details.values()}
    issues = []
    for group in groups.values():
        if group["axis"] != "actions":
            continue
        verbs = [by_id[k] for k in group["members"]]
        modes = {(d["modal"] or {}).get("text") for d in verbs}
        if ((modes & NEG and modes & (MAY | MUST)) or (modes & MUST and modes & MAY)):
            issues.append("check_modal_scope:" + "/".join(d["action_text"] for d in verbs))
    return issues
