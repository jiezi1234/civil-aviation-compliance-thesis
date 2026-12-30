"""Find comparable conditions in verified readings, never infer a user's circumstances.

Only a focused individual question enters this check. A time, duty or recipient has to
differ within one version. If a comparison isn't supported, leave the ordinary evidence
selector in charge. The rules can ask a question, never generate an answer or a duration.
"""
from collections import defaultdict
import re

from . import answer, clarification, condition_evidence, condition_rules, scope
from .scope import shared

DURATION = re.compile(r"(?:非?\d+|[零〇一二两三四五六七八九十百千半]+)个?(?:工作|自然|日历)?(?:小时|学时|分钟|日|天|月|年|周)|(?:长期|持续|永久)有效")
NUMBERED = re.compile(r"^(?:第[一二三四五六七八九十百千万〇零\d.]+条|[(（][一二三四五六七八九十百千万〇零\da-z]+[）)])+")
NAME = r"[\u3400-\u9fffA-Za-z0-9·-]"
DEADLINE = re.compile(r"(?P<time>[\d零一二三四五六七八九十百]+个?(?:工作|自然|日历)?[天日])(?:之)?(?:前|内),?(?P<action>[^,;。:]{2,45})")
VERB = re.compile(r"完成|报送|提交|送达|颁发|签发|发放|作出|提出|组织|举行|受理|通知|告知|核发|办理|报告|公布|登记|审核|审批|备案|公示")
STEPPED = re.compile(r"(?:这|哪|那)一?(?:步|环节|阶段)|办理时间|这一项|轮到")
RECORD = re.compile(r"留|保存|保管|存档|保留|归档")


def readings(question, hits, limit, selection=None):
    """Allocate the existing read budget. A lower-ranked matching deadline can be decisive."""
    if not hits:
        return []
    q = scope.compact(question)
    label = selection.get("value") if selection else ""
    prior = set(selection.get("support", ())) if selection else set()
    title = hits[0]["document_title"]
    def key(pair):
        index,hit = pair
        snippet = scope.compact(hit["snippet"])
        if label:
            # A snippet may omit the relevant heading or split a Chinese phrase.
            # Don't displace the best hit with five mentions from weaker hits.
            # Prior IDs only reorder *this* tool response, never grant access.
            exact = scope.compact(label).upper() in snippet.upper()
            return (0 if index==0 else 1 if hit["unit_id"] in prior else 2 if exact else 3, index)
        if STEPPED.search(q):
            # Review adjacent steps before recency or general articles from the same title.
            return (0 if index==0 else 1 if hit["document_title"]==title
                    and DEADLINE.search(snippet) else 2, index)
        return (0,index)
    return [h["unit_id"] for _,h in sorted(enumerate(hits),key=key)[:limit]]


def named_measure(question, hit):
    """Preserve a leading, explicitly named measurement during planner pruning.

    This only reserves a read. Neither a number nor a snippet is an answer.
    """
    q = scope.compact(question)
    snippet = scope.compact(hit["snippet"])
    if not scope.FACET.search(q) or scope.GENERAL.search(q) or not DURATION.search(snippet):
        return False
    groups = defaultdict(dict)
    _collect(q,NUMBERED.sub("",snippet),groups)
    for pairs in groups.values():
        for label,outcome in pairs.items():
            if not isinstance(outcome,str) or len(label)<3 or label not in q:
                continue
            unit = re.search("学时|小时|分钟|工作日|天|年|个月|周|日",outcome)
            if unit and unit[0] in q:
                return True
    return False


def _stage(text):
    text = re.sub(r"\(附件[^)]*\)$","",text)
    if re.match("不能|未能|未|无法|没有|不予",text) or (text.endswith("通知书") and not text.startswith("通知")):
        return None
    # Keep the decision stage neutral, without offering its possible outcomes as facts.
    if re.fullmatch(r"作出(?:是否|准予或|批准或|同意或)[^,;。]{1,34}决定",text):
        return "作出决定"
    verbs = list(VERB.finditer(text))
    if not verbs:
        return None
    action = verbs[-1] if text.startswith("将") else verbs[0]
    label = text[action.start():].removesuffix("的")
    return label if 2<=len(label)<=18 and re.fullmatch(NAME+"+",label) else None


def _collect(q,body,groups):
    """Collect literal noun phrases before parallel predicates or after parallel deadlines."""
    def add(group,label,outcome):
        # "颁发批准函" is a quoted step, not permission to approve an application.
        safe = re.sub(r"批准(?=证书$|函$|书$|文件$)","",label or "")
        if (label and 2<=len(label)<=18 and re.fullmatch(NAME+"+",label)
                and not clarification.UNSAFE.search(safe) and outcome):
            groups[group].setdefault(label,outcome)

    if re.search("发生|事发|事件",q) and re.search("境[内外]发生",body):
        for match in re.finditer(r"(?:在)?(?:我国|中国)?(境内|境外)发生",body):
            if DURATION.search(body) and len(shared(q,body))>=3:
                add("location",match[1], tuple(v[0] for v in DURATION.finditer(body)))
    if STEPPED.search(q):
        for m in DEADLINE.finditer(body):
            add("phase",_stage(m["action"]),m["time"])
    if re.search("向谁|向哪|哪里|递交|交给",q):
        for match in re.finditer(r"("+NAME+r"{2,16}(?:人员|单位|机构|企业|部门|个人))申请[^,。;]{0,14},(?:应当|应|须)?向("+NAME+r"{2,22}?)提出申请",body):
            add("applicant",match[1],match[2])
        for match in re.finditer(r"申请人向所在("+NAME+r"{2,16}?)提出申请",body):
            add("applicant",match[1],match[1])
    if "有效" in q:
        for match in re.finditer(r"有效(?:时间|期)为([^,;。]{1,14}?)的("+NAME+r"{2,15})\(([A-Z0-9]{2,8})\)",body):
            if match[2] in q and DURATION.search(match[1]):
                add("code:"+match[2],match[3],match[1])
    for part in re.split(r"[;。\n]",body):
        part = NUMBERED.sub("",part)
        if not (duration := DURATION.search(part)):
            continue
        if re.search("提前|多久|时限",q):
            match = re.search(r"(?:需|拟|申请)("+NAME+r"{2,16}),?(?:应当|应|须)提前",part)
            if match and shared(q,match[1]):
                add("operation",match[1],duration[0])
        if "有效" in q:
            # The two alternatives can be different objects, or different qualifiers
            # of a common object (e.g. two modes of training for the same certificate).
            match = re.search(r"(?:^|,)("+NAME+r"{2,16}?)的("+NAME+r"{2,13}?(?:证书|证|执照|许可)),",part)
            if match and match[2] in q and "有效" in part[match.end():]:
                add("condition:"+match[2],match[1],duration[0])
            for match in re.finditer(r"("+NAME+r"{2,16}?(?:证书|证|执照|签署|许可|批件|批复))(?:的)?有效期(?!满|内|届满)",part):
                obj = re.split("恢复|重新取得|颁发的|签发的",match[1])[-1]
                if shared(q,obj):
                    add("object",obj,duration[0])
        if re.search(r"学时|课时|培训|训练|课程",q):
            match = re.match(r"("+NAME+r"{2,14}?(?:培训|训练|课程|考试))(?:总计|合计|共计|总学时|时长|时间)",part)
            if match and shared(q,match[1]):
                add("course",match[1],duration[0])
        if re.search("可以|能否|是否|必须|需要|应当",q):
            match = re.match(r"("+NAME+r"{2,16}?)(?:应当|可以|必须|不得)("+NAME+r"{2,24})",part)
            if match and not re.search(r"\d",match[1]) and shared(q,match[1]) and shared(q,match[2]):
                add("subject",match[1],match[2])


def _prompt(q,bodies):
    groups = defaultdict(dict)
    stated = clarification.NAMES.sub("",q)
    for body in bodies:
        _collect(q,NUMBERED.sub("",body),groups)
        # Prefer a complete, in-article comparison over unrelated deadlines in
        # other articles (e.g. notice deadlines versus a decision and its service).
        if len(groups["phase"]) == 2 and len(set(groups["phase"].values()))==2:
            break
        # An explicit exception to the retention duty. Ask whether it applies without
        # implying any minimum for the exceptional case, or assuming the general case.
        if RECORD.search(q) and RECORD.search(body) and DURATION.search(body):
            related = re.search(r"与([^。;]{2,30}?(?:调查|案件|诉讼|事故))有关的("+NAME+r"{2,10}),",body)
            if related and related[2] in q and related[1][-2:] not in q:
                predicate = related[1][-2:]
                prompt = clarification.prompt("event",f"这批{related[2]}是否与{related[1]}有关？",
                                              ["与"+predicate+"有关","与"+predicate+"无关"])
                return prompt | dict(predicate=predicate)
    for group, pairs in groups.items():
        labels = list(pairs)
        if not 2<=len(labels)<=3 or len(set(pairs.values()))<2:
            continue
        if group.startswith("code:"):
            name = group.split(":",1)[1]
            if any(re.search(r"(?<![A-Za-z])"+re.escape(o)+r"(?![A-Za-z])",stated,re.I) for o in labels):
                continue
            return clarification.prompt("operation",f"你指的是哪种{name}？请核对类别代码。",labels)
        if scope.match_option(labels,stated):
            continue
        if group=="location":
            if scope.EVENT_PLACE.search(scope.event_places(stated)):
                continue
            return clarification.prompt("location","这次事件的发生地点在境内还是境外？",labels)
        slot = {"phase":"phase","applicant":"subject","subject":"subject","operation":"event"}.get(group,"operation")
        prompt = clarification.choice_question(slot,labels)
        if group=="applicant":
            prompt["question"] = "申请人在哪类单位或部门工作？"
        if group=="object":
            prompt["question"] = "你要核对哪一种证件或资质的有效期？"
        return prompt
    return None


def _has_option(prompt,label,text):
    if prompt["slot"]=="phase":
        return any(_stage(m["action"])==label for m in DEADLINE.finditer(text))
    return prompt.get("predicate",label) in text


def discover(question, sources):
    """Compare only checked bodies from a common version, never links or retrieval snippets."""
    if not scope.individual(question):
        return None
    answer.segments(sources)  # also verifies each body digest and declared span
    q = scope.compact(question)
    by_version = defaultdict(list)
    for row in sources.values():
        body = scope.compact(row["span"][2])
        if len(shared(q,row["title"]+body))>=2:
            by_version[row["doc_version_id"]].append(row)
    if not by_version:
        return None
    # Only the leading relevant document can justify a local choice; conflicting
    # comparisons across editions or documents need the ordinary evidence selector.
    def candidate(group):
        # Old callers rely on complete, verified statements for the pre-existing
        # duration, validity, exception and applicant rules.
        return (_prompt(q,[scope.compact(r["span"][2]) for r in group])
                or condition_rules.discover(q,group))
    choices = [candidate(group) for group in by_version.values()]
    if choices[0] is None:
        return None
    # Distinguish attachments on one publication page from editions sharing a title.
    # An ancillary attachment with no comparable rule cannot nullify a complete pair.
    lead, *rest = (group[0] for group in by_version.values())
    for other,choice in zip(rest,choices[1:],strict=True):
        if lead["title"]==other["title"] and (choice or not lead.get("source_id")
                                              or lead["source_id"]!=other.get("source_id")):
            return None
    def compatible(p):
        if p["slot"]!=choices[0]["slot"] or p.get("measure")!=choices[0].get("measure"):
            return False
        return (len(p["options"])==len(choices[0]["options"]) and
                all(any(a in b or b in a for b in choices[0]["options"]) for a in p["options"]))
    if any(p and not compatible(p) for p in choices[1:]):
        return None
    version = next(iter(by_version))
    prompt = choices[0]
    if "proofs" in prompt:
        return prompt
    support = {label:[r["unit_id"] for r in by_version[version]
                      if _has_option(prompt,label,scope.compact(r["span"][2]))]
               for label in prompt["options"]}
    return prompt | dict(version=version,support=support)


LIMIT = re.compile(r"("+NAME+r"{2,16}?(?:证书|证|执照|许可|签署|批件))(?:的)?有效期"
                   r"(?:最长|最短|一般)?(?:不得超过|不超过|不得少于|不低于|不能超过|不能少于)")


def include_limits(question, sources, cites):
    """Keep co-applicable validity limits from the same clause and named object.

    Only expand an already verified answer. No inferred date, new article, or
    replacement of an empty/partial model decision is permitted.
    """
    q = clarification.NAMES.sub("",scope.compact(question))
    if "有效" not in q:
        return cites
    catalog = answer.segments(sources)
    selected = []
    expanded = False
    for c in cites:
        labels = {m[1] for m in LIMIT.finditer(NUMBERED.sub("",scope.compact(c["focus"]))) if m[1] in q}
        for sid,(ref,a,b) in catalog.items():
            if ref!=c["ref"]:
                continue
            if c["start"]<=a<b<=c["end"]:
                selected.append(sid)
            elif labels:
                sentence = NUMBERED.sub("",scope.compact(c["text"][a:b]))
                if any(m[1] in labels for m in LIMIT.finditer(sentence)):
                    selected.append(sid)
                    expanded = True
    if not expanded:
        return cites
    if len(selected)>6:
        return []
    return answer.verify(dict(status="found",citations=selected),sources)[1]


def covers(selection, sources, cites):
    """Reject a citation for only the opposite branch, even if its offsets are valid."""
    if selection.get("proofs"):
        return condition_evidence.covers(selection,sources,cites)
    value = scope.compact(selection["value"])
    if value not in selection["options"]:
        return True
    if selection.get("predicate"):
        predicate = selection["predicate"]
        # A retention exception alone cannot establish the general period, or vice versa.
        applies = value==selection["options"][0]
        return any(predicate in c["text"] and
                   (predicate in c["focus"] if applies else DURATION.search(scope.compact(c["focus"])))
                   for c in cites)
    if selection.get("version") and selection.get("slot")=="phase":
        # A decision mentioned only as the starting point of a later step is
        # not evidence of the deadline for making that decision.
        return any(_has_option(selection,value,scope.compact(c["focus"])) for c in cites)
    if not any(value in scope.compact(r["span"][2]) for r in sources.values()):
        return not selection.get("version")
    others = [scope.compact(x) for x in selection["options"] if x!=selection["value"]]
    for c in cites:
        body, focus = scope.compact(c["text"]), scope.compact(c["focus"])
        if value in focus:
            continue
        if any(o in focus for o in others) or (value not in body and any(o in body for o in others)):
            return False
    return any(value in scope.compact(c["text"]) for c in cites)
