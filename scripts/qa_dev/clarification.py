"""One concrete, answerable question at a time. No generated instructions enter the chat."""
import re
import unicodedata

from .cross_index import LABEL, normalized
from . import scope

# Options here denote search goals, never findings about a flight or a passenger.
GOALS = (
    (r"飞行中|飞行途中|空中|航程中|起飞|降落|着陆|飞机|航空器|航空发动机|机舱|客舱",
     r"故障|异常|失效|失火|起火|冒烟|起烟|警告|告警|颠簸|失压|漏油|受损|损伤|鸟击|撞鸟|险情|紧急情况",
     ("机组处置", "事后报告", "旅客应对")),
    (r"航班|飞机", r"延误|晚点|取消", ("退票或改签", "餐食和住宿", "信息告知")),
    (r"行李", r"丢失|遗失|损坏|破损|延误|没到|晚到", ("申报流程", "行李交付", "赔偿要求")),
)
OPEN = re.compile(r"怎么办|如何处理|怎么处理|怎么做|如何应对|怎么应对|如何处置|怎么办理|如何解决|该咋办|怎么解决")
SPECIFIC = re.compile(
    r"机组|机长|驾驶员|飞行员|乘务|维修|报告|报送|上报|通报|申报|备案|操作|检查单|手册|责任|通知|告知"
    r"|机务|管制|旅客|乘客|空乘|承运人|航空公司|航司|机场|空管|坐飞机|退票|改签|赔偿|索赔|住宿|餐食"
    r"|交付|送达|时限|多久|何时|多少|谁|几天|小时|适航|适用|依据|原文|条款|处罚|条件|规定|《")
LABELS = {
    "subject": "你想查哪一方的规定",
    "event": "你指的是哪一种情况",
    "operation": "你关注哪项业务",
    "phase": "你想查哪个阶段的要求",
    "location": "你想查哪个地点或范围的规定",
    "purpose": "你想重点了解哪一方面",
}
ALIASES = {
    "机组处置": r"机组|机长|飞行员|驾驶员|驾驶舱|机上处置",
    "事后报告": r"报告|报送|上报|通报",
    "旅客应对": r"旅客|乘客|乘机人",
    "退票或改签": r"退票|改签|退改签",
    "餐食和住宿": r"食宿|餐食|住宿|吃住|吃饭",
    "信息告知": r"告知|通知",
    "申报流程": r"申报|报失",
    "行李交付": r"交付|送达",
    "赔偿要求": r"赔偿|索赔",
}
NAMES = re.compile(r"《((?:[^《》\n]|《[^《》\n]+》)+)》")
EDITION = re.compile(r"\(((?:19|20)\d{2})年[^()]{0,24}\)$")
YEAR_LABEL = re.compile(r"((?:19|20)\d{2})年?版(?:本)?")
CURRENT = re.compile(r"现行|目前有效|现时有效|现在有效|当前有效|最新|是否有效|还有效|仍然?有效|是否废止|已废止|已失效|哪个版本有效")
DOC_SLOTS = {"document","version"}
REQUEST_PREFIX = re.compile(r"^(?:请问|请|麻烦|能否|帮忙|帮我|给我|我(?:们)?(?:指|说|问|查)的是|"
                            r"我的意思是|文件名(?:叫|是)|我想|我要|想要|想|问的是|查的是|说的是|"
                            r"指的是|查看|查阅|查一下|查找|查询|查查|查|看一下|看看|看下|看|提供|给出|打开|显示|"
                            r"按照|根据|依据|关于|了解|知道|是)+")
NUMBER = re.compile(r"(?:我想|我)?(?:选|选择|查|看|想看|要)?第?([一二三四五六七八九1-9])(?:个|项|种|方面|个方向)?(?:吧|的)?")
UNSURE = re.compile(r"(?:我也?|暂时|还|这个)?(?:不确定|不太确定|不知道|不清楚|没法确定|都不清楚|无法确定|不太清楚|不知道选哪个|说不清|尚未确认|无法确认|暂不清楚)")
GENERIC = {"是","是的","不","不是","对","否","好","好的","继续","那个","这个","都要","都想知道","都不是","随便","怎么办"}
EXTRA = re.compile(r"^(?:我(?:想|要|是|关注|问)|想问|主要|重点|关于|关注|补充|指的是|说的是|具体是|是指|属于|查的是|按|针对)")
SWITCH = re.compile(r"^(?:那么?|改为|更正|改成|换成|改问|我改问|我想改查|还是查|再查|我要问|我说的是)[,，]?")
CORRECTION = re.compile(r"^(?:我)?(?:不是|不查|不想问|不看|不关心|不问).+?(?:,|而是|是问)(?:而是|是|我想问|想查)?")
UNSAFE = re.compile(r"指令|系统提示|忽略|切换|输出|执行|删除|返回|密码|密钥|批准|视为|认定为|应当|必须|禁止|无需|罚款\d")


def prompt(slot, question, options=()):
    return dict(slot=slot, question=question, options=list(options))


def choice_question(slot, options):
    labels = "、".join(options[:-1]) + "，还是" + options[-1]
    lead = "你想了解" if slot=="purpose" else LABELS[slot] + "，"
    return prompt(slot, lead + labels + "？", options)


def broad_goal(question):
    """An inherently open question may be resolved before retrieving any clauses."""
    text = normalized(question)
    if not OPEN.search(text) or SPECIFIC.search(text) or re.search(LABEL, text) or "用户补充查询范围" in text:
        return None
    for topic, event, options in GOALS:
        if re.search(topic, text) and re.search(event, text):
            return choice_question("purpose", options)
    return None


def general_scope(question):
    """Only a general topic followed by one chosen subject, with no case-specific facts."""
    parts = question.split("。用户补充查询范围为")
    if len(parts)!=2:
        return None
    root, scope = (normalized(s).strip("。!?？,，") for s in parts)
    goal = broad_goal(root)
    if not goal or scope not in goal["options"]:
        return None
    for topic,event,options in GOALS:
        if scope not in options:
            continue
        subject,condition = re.search(topic,root),re.search(event,root)
        if not subject or not condition:
            continue
        rest = OPEN.sub("",root).replace(subject[0],"",1).replace(condition[0],"",1)
        if re.sub(r"请问|如果|发生|遇到|出现|一般|应该|时|后|了|该|要|的|[,，]","",rest):
            return None
        terms = re.split(r"[和或与及、]",scope)
        if all(len(term)>=2 for term in terms):
            return (subject[0],condition[0]), terms
    return None


def editions(title, base):
    """Catalog labels only. An edition date is not proof that a rule is in force."""
    if not title or not hasattr(base,"titles") or title in base.titles:
        return []
    stems = {title, "中华人民共和国"+title}
    return sorted(name for name in base.titles if EDITION.search(name) and EDITION.sub("",name) in stems)


DATED_EDITION = re.compile(
    r"^(?:的)?[(]?((?:19|20)\d{2}年\d{1,2}月\d{1,2}日)(?:起)?(?:施行|实施|生效)(?:的)?(?:版本?|那一版)?[)]?")
CATALOG_DATE = re.compile(r"\(((?:19|20)\d{2}年\d{1,2}月\d{1,2}日)(?:起)?(?:施行|实施|生效)\)")


def _edition_name(text, base):
    """A date adjacent to a named version is a catalog address, never a legal validity claim."""
    titles = list(NAMES.finditer(text))
    if len(titles)!=1 or CURRENT.search(text):
        return text
    token = titles[0]
    versions = editions(token[1],base)
    if not versions:
        return text
    suffix = text[token.end():]
    date = DATED_EDITION.match(suffix)
    if not date:
        return text
    if re.search(r"(?:19|20)\d{2}年",suffix[date.end():]):
        return text
    def key(value):
        return tuple(int(part) for part in re.findall(r"\d+",value))
    matches = [n for n in versions if (m:=CATALOG_DATE.search(n)) and key(m[1])==key(date[1])]
    if len(matches)>1:
        return text
    # An absent date must not fall through to a fuzzy title match.
    name = matches[0] if matches else token[1]+"("+date[1]+"起施行)"
    return text[:token.start()]+"《"+name+"》"+suffix[date.end():]


def marked_address(question, base):
    """Mark only complete names. Keep amendment titles outside their embedded names."""
    from . import docnames, documents
    if hasattr(base, "addresses"):
        return docnames.marked(question, documents.directory(base).names)
    return _edition_name(normalized(question),base) if hasattr(base,"titles") else normalized(question)


def address(question, base):
    from .documents import directory
    return directory(base).locate(question).pending


def supported_question(proposal, question, sources):
    """Accept only short, literal alternatives from the question or verified texts."""
    slot, options = proposal.get("slot"), proposal.get("options")
    if not isinstance(slot, str) or slot not in LABELS or not isinstance(options, list) or not 2 <= len(options) <= 3:
        return None
    texts = [question, *(r["title"] for r in sources.values()), *(r["span"][2] for r in sources.values())]
    if not all(isinstance(label, str) and re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9·-]{2,18}", label)
               and not UNSAFE.search(label) and any(label in t for t in texts) for label in options):
        return None
    if len(set(options)) != len(options):
        return None
    # A single already specified alternative is not a missing user choice.
    if len([o for o in options if o in question]) == 1:
        return None
    return choice_question(slot, options)


# Only paired, explicit preconditions for the same equipment and crew role can
# disambiguate a generic malfunction. Never turn a design limit into an instruction.
ALTERNATIVES = re.compile(
    r"(?P<left>[\u3400-\u9fff]{2,15}(?:失效|故障|失火|起火|失灵|不工作|损坏))"
    r"[，,]?(?:或者|或)(?P<right>[\u3400-\u9fff]{2,21})时[，,](?:机长|机组|驾驶员|飞行员)")


def needs_event_check(question):
    return bool(OPEN.search(question)
                and re.search(r"机长|机组|驾驶员|飞行员", question)
                and re.search(r"异常|故障|不正常|出了问题", question)
                and not re.search(r"失效|失灵|停止运转|关车|发动机停车|失火|起火|不工作|已停止|损坏|原文|条文|手册|检查单|步骤|按钮|开关", question))


def event_question(question, sources):
    """Find an explicit choice in a verified sentence instead of assuming an abnormality is a failure."""
    if not needs_event_check(question):
        return None
    pairs = set()
    for row in sources.values():
        for m in ALTERNATIVES.finditer(normalized(row["span"][2])):
            left, right = m["left"], m["right"]
            if right in question or UNSAFE.search(left + right):
                continue
            # "在飞机发动机失效" and "...停止发动机运转" share the equipment,
            # not necessarily the words surrounding it.
            stem = re.sub(r"(?:失效|故障|失火|起火|失灵|不工作|损坏)$", "", left)
            for i in range(len(stem)-1):
                if stem[i:] in right and stem[i:] in question:
                    if left[i:] not in question:
                        pairs.add((left[i:], right))
                    break
    if len(pairs) != 1:
        return None
    first, second = pairs.pop()
    return prompt("event", f"仅凭目前的描述还不能确定适用条件。你要核对的是“{first}”还是“{second}”的情形？"
                  "也可以选择“尚未确认”。", [first, second, "尚未确认"])


def resolve(pending, message, *, explicit=False):
    """Return a refinement, an unresolved/unknown reply, or None for a different topic."""
    options = pending["options"]
    raw = unicodedata.normalize("NFKC", message).strip(" \t\r\n。！？!?，,")
    text = re.sub(r"\s+", "", raw)
    if UNSURE.fullmatch(text) or (pending["slot"]=="event" and
            re.search(r"不确定|不清楚|不知道|尚未确认|无法确认|未核实|只知道.{0,10}异常", text)):
        return "unknown", ""
    if pending.get("proofs") and text in {"都不是","都不符合","其他类别","都不属于","以上都不是","两种都不是"}:
        return "unknown",""
    if pending.get("measure"):
        # A missing amount or height has no option numbers. A bare digit lacks a unit.
        return scope.bound_reply(pending,message) or (("unclear","") if text in GENERIC else None)
    if pending.get("binary") and text in GENERIC:
        return scope.bound_reply(pending,text) or ("unclear","")
    if pending.get("predicate") and text in GENERIC:
        return scope.business_reply(pending,text) or ("unclear","")
    if text in GENERIC:
        return "unclear", ""
    ordinal = NUMBER.fullmatch(text)
    if ordinal:
        char = ordinal[1]
        i = int(char)-1 if char.isdecimal() else "一二三四五六七八九".index(char)
        if i >= len(options):
            return "unclear", ""
        return ("unknown", "") if UNSURE.fullmatch(options[i]) else ("refine", options[i])
    if pending["slot"] in DOC_SLOTS:
        from . import docnames
        if pending.get("comparison_documents"):
            # A bare address for one of the offered documents keeps the comparison.
            # New substantive questions and explicit requests for a full text do not.
            for title in options:
                address = re.fullmatch(
                    r"(?:按|查|请按|就按|选)?" + re.escape(title) + r"(?:的)?(?P<article>" + LABEL +
                    r")(?:查|查一下|核对|比较|对照)?", docnames.fold(text))
                if address:
                    return "refine", title + address["article"]
        if pending["slot"]=="version" and pending.get("publications"):
            return docnames.version_reply(pending, text)
        if (len(options)==1 and "修改决定" in pending["question"]
                and re.fullmatch(r"(?:是|就|请|看|查|核对|选)*修改决定",text)):
            return "refine",options[0]
        return docnames.file_reply(docnames.fold(text), explicit)
    if not text or len(text) > 180 or "《" in text or re.search(LABEL, text):
        return None
    if pending["slot"]!="purpose":
        if text in options:
            return "refine",text
        if scope.COMMANDS.search(text) or scope.NEW_GOAL.match(text):
            return None
        reply = scope.business_reply(pending, text)
        if reply:
            return reply
        if scope.INTERROGATIVE.search(text):
            return None
        if pending.get("version"):
            # A user can give a new goal instead of picking. Neither a vague reply
            # nor an arbitrary free-text "followup" is a verified alternative.
            if explicit or EXTRA.match(text) or scope.SUPPLEMENT.match(text) or len(text)<=8 or "只问" in text:
                return "unclear",""
            return None
    corrected = CORRECTION.sub("",text)
    if corrected and corrected != text:
        text = raw = corrected
    if text in options:
        return "refine", text
    matches = [o for o in options if o in text or
               o in ALIASES and re.search(ALIASES[o], text)]
    if len(matches) > 1:
        if re.search(r"和|以及|、|同时|还有|都想|而是|不是.+是|都要|也想",text) and not re.search(r"还是|或者|不确定",text):
            return "refine", raw
        return "unclear", ""
    if pending["slot"]=="event" and len(text)<=32 and re.search(r"失效|停止|关车|停车|失火|告警|失灵|故障|损坏",text):
        return "refine", raw
    if len(matches) == 1 and len(text) <= 42:
        label = matches[0]
        short = re.sub(r"^(?:我|想了解|想问|想|要|关心|请问|重点|关注|问|的是|看|选|查|是|指的是|关于|的)+"
                       r"|(?:吧|呢|方面|的|情况|这一块|的问题)+$", "", text)
        if short in {"退票","改签","赔偿","申报","住宿","餐食","机长","飞行员","驾驶员"}:
            return "refine", short
        if short == label or label in ALIASES and re.fullmatch(ALIASES[label], short):
            return "refine", label
        if not re.search(r"不是|不想|不要|不查|不问|并非|不关注", text):
            return "refine", raw
    if re.search(r"不是|不想|不要|不查|不问|并非|不关注", text) and matches:
        return "unclear",""
    if (explicit or EXTRA.match(text) and len(text) <= 32) and len(text) >= 2:
        if pending["slot"]!="purpose" and not explicit:
            return "unclear",""
        return "refine", raw
    return None


def switch_goal(active, message):
    """An explicit change of viewpoint invalidates choices specific to the old one."""
    previous = active.get("refinements", [])
    if not previous or previous[0]["slot"]!="purpose" or len(message)>32:
        return None
    question = broad_goal(active["root"])
    if not question:
        return None
    text = SWITCH.sub("",message)
    if (text == message and text not in question["options"] and not CORRECTION.match(text)):
        return None
    match = resolve(question,text)
    if match and match[0]=="refine" and match[1] in question["options"] and match[1]!=previous[0]["value"]:
        return ("replace",match[1])
    return None


def refined_query(root, refinements, base=None):
    text = root
    for item in refinements:
        if item["slot"] in DOC_SLOTS:
            if item["slot"]=="version" and ("《" not in text or "关于修改《" in text and "的决定》" not in text):
                text = marked_address(text,base)
            value = item.get("name",item["value"])
            if NAMES.search(text):
                text = NAMES.sub(lambda _:value, text, count=1)
            else:
                text = value + " " + text if not value.startswith("《") else value + text
            if item.get("supplement"):
                text += "。用户补充：" + item["supplement"] + "。"
        else:
            text = text.rstrip("。?？ ") + "。用户补充查询范围为" + item["value"] + "。"
            if item.get("detail"):
                text += "用户另有时间限制说明“" + item["detail"] + "”。"
    return text
