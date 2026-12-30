"""One concrete, answerable question at a time. No generated instructions enter the chat."""
import re
import unicodedata

from .cross_index import LABEL, article, normalized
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
CURRENT = re.compile(r"现行|目前有效|现时有效|现在有效|当前有效|最新|是否有效|还有效|已废止|已失效")
DOC_SLOTS = {"document","version"}
REQUEST_PREFIX = re.compile(r"^(?:请问|请|麻烦|能否|帮忙|帮我|给我|我(?:们)?(?:指|说|问|查)的是|"
                            r"我的意思是|文件名(?:叫|是)|我想|我要|想要|想|问的是|查的是|说的是|"
                            r"指的是|查看|查阅|查一下|查找|查询|查查|查|看一下|看看|看下|看|提供|给出|打开|显示|"
                            r"按照|根据|依据|关于|了解|知道|是)+")
NUMBER = re.compile(r"(?:我想|我)?(?:选|选择|查|看|想看|要)?第?([一二三四五六七八九1-9])(?:个|项|种|方面|个方向)?(?:吧|的)?")
UNSURE = re.compile(r"(?:我也?|暂时|还|这个)?(?:不确定|不知道|不清楚|没法确定|都不清楚|无法确定|不太清楚|不知道选哪个|说不清|尚未确认|无法确认|暂不清楚)")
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
    """Recognize a catalog title next to a single label, without guessing from subject words."""
    text = normalized(question)
    if not hasattr(base,"titles"):
        return text
    text = _edition_name(text,base)
    labels = list(re.finditer(LABEL,text))
    if len(labels)!=1:
        return text
    before = text[:labels[0].start()]
    bare = re.sub(r"(?:中的|里的|中|里|的|[,、:])$", "", REQUEST_PREFIX.sub("",before))
    if "《" in text or "》" in text:
        if not (text.count("《")==text.count("》")==1 and NAMES.search(bare) and YEAR_LABEL.search(bare)):
            return text
        bare = NAMES.sub(r"\1",bare)
    match = re.match(r"(?:现行|最新)的?",bare)
    qualifier = match[0] if match else ""
    bare = bare[len(qualifier):]
    years = YEAR_LABEL.findall(bare)
    if len(years)==1 and bare not in base.titles:
        stem = re.sub(r"[（(]?"+YEAR_LABEL.pattern+r"[)）]?的?", "", bare)
        versions = editions(stem,base)
        if versions:
            matches = [v for v in versions if EDITION.search(v)[1]==years[0]]
            # Never fall back to another year when the requested edition is missing.
            bare = matches[0] if len(matches)==1 else f"{stem}({years[0]}年版)"
            return qualifier + "《" + bare + "》" + text[labels[0].start():]
    if len(bare)<3:
        return text
    if bare not in base.titles:
        # Only documented edition suffixes and the formal country prefix may be omitted.
        if not any(EDITION.sub("",name) in {bare, "中华人民共和国"+bare} for name in base.titles):
            return text
    return qualifier + "《" + bare + "》" + text[labels[0].start():]


def address(question, base):
    """Use actual development titles only. Do not pick one version by retrieval rank."""
    text = marked_address(question,base)
    numbers = re.findall(LABEL, text)
    titles = NAMES.findall(text)
    if len(numbers) > 1 or len(titles) > 1:
        return None
    title = titles[0] if titles else ""
    versions = editions(title,base)
    if 2 <= len(versions) <= 3:
        item = "的"+numbers[0] if numbers else ""
        return prompt("version", f"开发库收录了同一份文件的多个版本。你想核对哪个版本{item}？"
                      "可以选择下方版本或回复年份。", ["《"+name+"》" for name in versions])
    if not numbers:
        return None
    label = article(numbers[0])
    candidates = sorted({name for name, number in base.addresses
                         if number == label and (not title or title in name)})
    if len(candidates) < 2:
        return None
    options = ["《" + name + "》" for name in candidates] if len(candidates) <= 3 else []
    return prompt("document", f"多份文件都有{numbers[0]}。你想查哪份文件？可以直接回复文件名。", options)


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
        if re.search(LABEL, text):
            return None
        if pending["slot"]=="version":
            year = re.fullmatch(r"(?:就|我|想|选|选择|查|看|要|是)*((?:19|20)\d{2})年?(?:修订|施行)?(?:的|版|版本|那版|那一版|的版本|年版)?",text)
            if year:
                matches = [o for o in options if (m := EDITION.search(o[1:-1])) and m[1]==year[1]]
                return ("refine",matches[0]) if len(matches)==1 else ("version_not_found","")
            if re.search(r"最新|现行|现在|当前|有效|旧版|新版|修订前|修订后",text) and not NAMES.search(text):
                # The development catalog cannot establish which edition currently applies.
                return "unverified_version",""
        named = NAMES.findall(text)
        if len(named)==1 and not NAMES.sub("",text).strip("是我想查问指的看请那份文件"):
            return "refine", "《" + named[0] + "》"
        if re.search(r"什么|多久|哪|怎么|如何|是否|谁|吗$",text):
            return None
        text = REQUEST_PREFIX.sub("",text)
        if 2 <= len(text) <= 160 and (text.endswith(("法","条例","办法","规则","规定","标准","细则","通知","规章","规范","要求","决定"))
                                      or explicit and "《" not in text):
            return "refine", "《" + text + "》"
        return None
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
            if item["slot"]=="version" and "《" not in text:
                text = marked_address(text,base)
            if NAMES.search(text):
                text = NAMES.sub(lambda _:item["value"], text, count=1)
            else:
                text = item["value"] + text
        else:
            text = text.rstrip("。?？ ") + "。用户补充查询范围为" + item["value"] + "。"
            if item.get("detail"):
                text += "用户另有时间限制说明“" + item["detail"] + "”。"
    return text
