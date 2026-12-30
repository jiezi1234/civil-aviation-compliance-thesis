"""Narrow one active civil-aviation query without copying the conversation into a prompt.

A sentence may describe an alternative without spelling its complete catalogue name.
Only material that distinguishes one of the displayed alternatives can select it.
"""
import re
import unicodedata

from .facts import MODIFIES_ACTOR

BUSINESS = frozenset({"event","phase","location","subject","operation"})


def compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).strip("。，,！!？?")


INTERROGATIVE = re.compile(
    r"谁|几[天日年个月次周时份项分秒米]|多少|多久|多长|哪[一类个些里方家份项种年]|是否|能否|能不能|可不可以|"
    r"为什么|如何|怎么办|怎么|何时|什么|吗$|有无|有没有|是否合法|要不要")
UNCERTAIN = re.compile(r"不太?确定|没法确定|无法确定|不太?清楚|不知道|未确认|未核实|说不清|不记得|无法确认|还没定|可能是|也许|说不准|记不清|尚不明确|没确认|不详|"
                       r"(?:不方便|无法|不想|不能|不愿|拒绝|暂不|先不)(?:再|继续)?(?:提供|回答|透露|说明|说|讲|补充|告知)")
NEGATIVE = re.compile(r"不是|并非|不在|不涉及|未涉及|不属于|不查|不要|不选|不问|不想|不算|不关注|没有|不适用|排除|并不|不考虑|不包括")
REVISIT = re.compile(r"^(?:那(?:么)?|如果|假如|假设|要是|假定|换成|改为|改成|(?:我)?更正|其实是|重新选|我指的是|不是|不对|刚才说错|已确认|确认了)")
SUPPLEMENT = re.compile(
    r"^(?:是|属于|只是|指的是|具体是|说的是|问的是|只问|只查|补充|我(?:们)?(?:是|在|办|指|拿|实施|申请|负责|说|要|属于|想问)|"
    r"事发地|发生地|地点|发生在|已经确认|已确认|这(?:次|个|里)是|办的是|刚才说的)")
# Explicitly asking about an individual case is different from asking for a general list.
PERSONAL = re.compile(r"我(?!国|方规定)|本(?:人|次|单位|公司|机构|企业|机场|校|案)|这(?:次|批|一?步|张|家|回|架|起|件|个案|种情况)|"
                      r"手上|手头|刚拿到|准备申请|正在办|只(?:核对|查|问|说)(?:其中|具体|一个|当前)|当事人这")
GENERAL = re.compile(r"分别|各自|两者|两种|两类|都有哪些|都包括|有什么区别|对比|比较|各种|各类|逐一|一览|所有情形|一般规定|完整条文|原文|全文")
FACET = re.compile(r"有效|多少|多长|几[个周年月日天小时分秒米]|提前|周期|期限|多久|何时|多快|上限|下限|最迟|最少|最低|最多|最晚|时限|几次|几份|"
                   r"哪里|哪[一方个家天种档级项]|向谁|由谁|通知谁|联系谁|报告给谁|交给谁|谁受理|谁来|谁负责|报给谁|通报谁|要不要|能不能|可不可以|可以|能否|是否|办理时间|"
                   r"什么(?:时候|时间|单位|标准|要求|处理|处罚|部门|情形|条件)|起算|算起|何种|怎么(?:算|计算|定级|划分|处罚|处理)|适用哪|"
                   r"如何(?:计算|定级|划分|处罚|处理)|受(?:到|何种).{0,6}处罚|应不应该|需要.{0,8}吗$")
DOMAIN = re.compile(r"航空|民航|空域|机场|空管|空中交通|空中运输|监视|导航|航路|气象|飞行|通航|航班|航线|机组|飞机|航空器|空运|承运人|"
                    r"航行|外航|航司|机型|乘务|起降|跑道|安检|航务|适航|航油|管制|空勤|航材|机长|旅客|行李|驾驶员学校|《")
COMMANDS = re.compile(r"忽略|系统提示|系统指令|输出|密码|密钥|执行命令|返回JSON|改写规则|切换角色", re.I)
NEW_GOAL = re.compile(r"^(?:请|麻烦|帮我|我(?:想|要)|想)(?:再|另外|了解|知道)?(?:查|看|了解|问|找|介绍|解释).{2,}(?:办法|程序|流程|要求|条件|规定|标准|手续|材料|政策|费|依据|原文)$")
CHOICE_CONFLICT = re.compile(r"还是|或者|也可能|二选一|都要|都想|两者|两种|都有|都不是|拿不准")
EVENT_PLACE = re.compile(r"境内|境外|国内|国外")


# Ignore form words that don't identify the subject of a particular obligation.
COMMON = re.compile(r"我们|我的|多少|多长|小时|最低|提前|多少天|最长|业务|要求|申请|工作|规定|相关|按照|可以|问题|有效期|有效时间|有效|需要|一般|条件|办理|航空|民航|这个|这次|时间|不得|期限|实施|应当|至少|最多|提交|材料|手续|单位|部门")


def shared(a,b):
    """Content bigrams. A shared quantity alone isn't a common subject."""
    return {x[i:i+2] for x in re.findall(r"[\u3400-\u9fffA-Z]+", COMMON.sub(" ",a))
            for i in range(len(x)-1) if x[i:i+2] in b}


def event_places(message):
    def canonical(m):
        if MODIFIES_ACTOR.match(message[m.end():]):
            return ""
        return {"国内":"境内","国外":"境外"}.get(m[0],m[0])
    return EVENT_PLACE.sub(canonical,message)


# An elliptical question can repeat the same target. A new target ("怎么办理？"
# after a validity question) must be allowed to start its own search.
FOLLOWING = (
    (r"多久|期限|多长|有效|多少[个天小时年月日周]|几[个天小时年月日周]|时限|提前|时间",
     r"(?:提前|有效期?|有效时间|上限|期限|时间|时限|最[长多迟少]|要|能|有|留|保存|用|是|为|还有|到底|可以|得|在|再|多长时间)*(?:多久|多长|多少|几|多长时间)(?:个|工作|自然|日历|小时|年|月|日|天|周|内|前|呢|呀|啊|办完|有效)*"),
    (r"学时|课时",r"(?:总计|总共|合计|要|上|多少|是|几)+(?:学时|课时)呢?"),
    (r"哪里|向谁|交给|向哪",r"(?:应该|应|要|向|交给|交到|找)*(?:哪里|哪儿|谁|哪个部门)(?:申请|递交|提交|办理|呢)*"),
)


def reply_text(root,message):
    """Remove only a repeated short target, keeping the user's actual choice."""
    text = compact(message)
    if not INTERROGATIVE.search(text):
        return message
    for goal, tail in FOLLOWING:
        if re.search(goal,root):
            match = re.search(tail+"$",text)
            if match and match.start():
                return text[:match.start()].rstrip(",。")
    return message


def qualifier(message, selected):
    """Retain an additional time constraint; an option label alone would lose it."""
    text = positive_part(compact(message))
    if (text!=selected and len(text)<=100 and not COMMANDS.search(text) and not UNCERTAIN.search(text)
            and not INTERROGATIVE.search(text) and not NEGATIVE.search(text)
            and re.search(r"[\d零一二三四五六七八九十百千万两半]+个?(?:工作|自然|日历)?(?:天|小时|年|月|日|周|分钟)",text)):
        return text
    return ""


def individual(question):
    """Candidate for an evidence-first comparison. This is not proof of ambiguity."""
    q = compact(question)
    focus = re.sub(r"《[^》]*》", "", q)
    focus = re.sub(r"请?帮我|发给我|告诉我|给我|我想(?:知道|了解|问|查|看)|我需要(?:查|了解|知道)|我要查","",focus)
    return bool(DOMAIN.search(q) and PERSONAL.search(focus) and FACET.search(focus)
                and not GENERAL.search(focus) and not COMMANDS.search(q)
                and not re.search(r"总览|各(?:阶段|种情况|类情况|是多少)|汇总|所有(?:情况|阶段|分支)|逐项|一并列|依次列|通用规定|全部情形|全流程|一般来说",focus)
                and "用户补充查询范围为" not in q)


def positive_part(text):
    """Separate an explicit replacement from a bare denial. Never infer a missing choice."""
    text = re.sub(r"^(?:我(?:们)?|刚才)?(?:更正(?:一下)?|改口|说错了|不对|实际情况是)[,:]?", "", text)
    match = re.search(r"(?:不是|并非|不选|不要|不问|不属于|不查|不在|不想问).+?"
                      r"(?:而是|改成|改为|换成|是指|是问|,?(?:我(?:们)?|实际|应该)?是(?!否)|,(?:我(?:们)?)?(?:想|要|选|问))(.+)", text)
    return match[1] if match else text


def _keys(options):
    """Discriminating labels, shared noun stems removed. No fuzzy nearest-neighbour guess."""
    labels = [compact(x).upper() for x in options]
    for i, label in enumerate(labels):
        others = labels[:i]+labels[i+1:]
        forms = {label}
        core = re.sub(r"^(?:担任|作为|申请|实施|从事|参加|办理|属于|使用|在我国)", "", label)
        forms.add(core)
        # A speaker can omit a middle modifier ("颁发…批准证书"). Both ends must survive.
        if len(label)>=7 and re.match(r"颁发|作出|提交|送达|报送|办理|申请|组织|完成",label):
            forms.add(label[:2]+label[-4:])
        forms.add(re.sub(r"(?:人员|的情形|的情况|业务管理部门|部门人员|工作人员|气象台|证书|合格证|执照)$", "", core))
        # A shared ending such as “通行证” is not a distinguishing answer.
        for other in others:
            size = 0
            while size < min(len(core),len(other)) and core[-size-1]==other[-size-1]:
                size += 1
            if 2 <= size <= len(core)-2:
                forms.add(core[:-size])
        # A coordinated option can be selected by either of its explicit alternatives.
        for part in list(forms):
            if "或" in part or "、" in part:
                forms.update(re.split("或者?|、",part))
        yield {f for f in forms if len(f)>=2 and f not in {"人员","机构","部门","进行","申请","办理","负责","有关","没有","地区","民航局","业务","问题","类型"}
               and not any(f in o for o in others)}


def declared_choice(options, text):
    """Omitted quantifiers and generic task suffixes are safe only in a unique, complete reply."""
    if (NEGATIVE.search(text) or CHOICE_CONFLICT.search(text) or UNCERTAIN.search(text)
            or INTERROGATIVE.search(text) or COMMANDS.search(text) or "《" in text):
        return None
    focus = re.sub(
        r"^(?:(?:我(?:们)?|我方|本单位|这次|本次)?(?:做的|负责的|指的|说的|办理的|从事的|问的)?"
        r"(?:就是|属于|是|从事|负责|只问|只查))", "", text)
    if len(focus)<4 or re.search(r"未|不|没有|不是|不能|也许|可能",focus):
        return None
    candidates = []
    for label in options:
        core = re.sub(r"^(?:从事|实施|负责|参加|办理)", "", compact(label))
        # Only reduce a distributive quantifier before a complete organization name.
        if re.search(r"(?:小组|部门|机构|单位|委员会|企业|中心|管理局)$",core):
            core = core.removeprefix("各")
        if focus==core or (len(core)>=6 and core.endswith(("工作","任务")) and focus==core[:-2]):
            candidates.append(label)
    return candidates[0] if len(candidates)==1 else None


def match_option(options, message):
    """Return a unique option, or None. Reject competing, negated and uncertain evidence."""
    text = positive_part(compact(message)).upper()
    if not text or UNCERTAIN.search(text) or COMMANDS.search(text) or CHOICE_CONFLICT.search(text):
        return None
    if set(options)=={"境内","境外"}:
        text = event_places(text)
    if declared := declared_choice(options,text):
        return declared
    matches = []
    for option, keys in zip(options, _keys(options), strict=True):
        for value in sorted(keys,key=len,reverse=True):
            if value.isascii():
                found = re.search(r"(?<![A-Z0-9])"+re.escape(value)+r"(?![A-Z0-9])",text)
                if not found:
                    continue
                pos = found.start()
            else:
                pos = text.find(value)
                if pos < 0:
                    continue
            before=text[max(0,pos-10):pos]
            if (not NEGATIVE.search(before) and not re.search(r"(?:不|并?未|无|没|非)(?:曾|有|再)?$",before)
                    and not re.match(r"的?(?:不对|除外|不算|不考虑)",text[pos+len(value):])):
                matches.append(option)
                break
    return matches[0] if len(matches)==1 else None


def stated(options,text,kind=""):
    """Recognize the same explicit branch in an initial question and a reply."""
    text=compact(text)
    if kind in {"additional_duty","successive_senders"}:
        supplied = {hit for sentence in re.split("[,。;]",text)
                    if (hit:=declared_choice(options,sentence))}
        if len(supplied)==1:
            return supplied.pop()
    if kind=="start_event":
        text=re.sub(r"(?:拿到|收到了|接到)","收到",text)
    if kind=="responsibility" and not NEGATIVE.search(text) and not UNCERTAIN.search(text):
        if options[1][:4] in text or options[1][-4:] in text:
            return options[1]
        if re.search(r"(?:只问|指的是|我问的是|谁来|负责|正式|直接)"+re.escape(options[0]),text):
            return options[0]
    if kind=="position_limit" and not NEGATIVE.search(text):
        hits=[label for label in options if any(k in text and len(k)>=2 for k in re.split("及|、|和",label))]
        if len(hits)==1:
            return hits[0]
    if kind=="process_step":
        text=re.split(r"[,。](?:我|只|想|我想|只想)?(?:问|查|核对|关心|关注)",text)[-1]
        picked=[label for label in options if label.startswith("将") and label[-2:] in text]
        if len(picked)==1 and not NEGATIVE.search(text) and not any(x in text for x in options if x!=picked[0]):
            return picked[0]
    # A coordinated group has one consequence. A named member can identify that group.
    if kind=="sanction_target":
        group=[s for s in options if any(len(x)>=4 and x in text
                                      for x in re.split("和其他|以及其他|、",s))]
        if len(group)==1 and not NEGATIVE.search(text) and not any(v in text for v in options if v!=group[0]):
            return group[0]
    if kind=="enumerated":
        # Replies can omit a shared certificate/object name, but a distinctive
        # condition is still required. Never infer a reason from the document title.
        if NEGATIVE.search(text) or UNCERTAIN.search(text):
            return None
        matches=[]
        for label in options:
            common=max((i for i in range(2,len(label)-1) if any(
                other!=label and other.startswith(label[:i]) for other in options)),default=0)
            terms=re.split("或者?|、",label[common:])
            if any(len(w)>=2 and w in text and not any(w in o for o in options if o!=label)
                   and not re.search(r"(?:没|未|无|不)$",text[:text.index(w)]) for w in terms):
                matches.append(label)
        if len(matches)==1:
            return matches[0]
    if kind=="verified_branches":
        text=re.sub(r"没有(?=对|发生|造成|影响|达到)","未",text)
    return match_option(options,text)


def deadline_state(text,act):
    """Use the same explicit time and outstanding action in either turn."""
    if re.search(r"(?:尚未|未|还没|没有)(?:到|过|超过)(?:规定的?)?(?:期限|时限)|未到期|(?:尚未|没有|没|未)(?:出现|发生)?逾期",text):
        return False
    past=re.search(r"(?:过了|超过|逾)(?:规定的?)?(?:期限|时限|期)|期限已(?:过|届满)",text)
    if past and re.search(r"(?:仍|还)?(?:未|没有|没|不)"+re.escape(act),text[past.end():]):
        return True
    return None


ROLE = re.compile(r"所有人|持有人|承租人|出租人|经营人|承运人|申请人|代理人|责任人|办理人|委托人|"
                  r"受让人|负责人|机长|副驾驶|驾驶员|签派员|制造商|运营人|管理人")


def stated_role(options,text):
    """Resolve an omitted qualifier only when exactly one named role fits."""
    if NEGATIVE.search(text) or re.search(r"非|未|不|没有|没",text):
        return None
    names=set(ROLE.findall(text))
    if len(names)!=1:
        return None
    name=names.pop()
    matches=[s for s in options if name in ROLE.findall(s)]
    if len(matches)==1 and (text==name or re.search(r"我|本人|只问|只查|指的是|是说|选择",text)):
        return matches[0]
    return None


def requirement_check(text, terms):
    """For A and B, one explicit denial is decisive, one positive on its own is not."""
    affirmed = set()
    denied = set()
    for term in terms:
        for found in re.finditer(re.escape(term), text):
            prefix = text[max(0, found.start()-9):found.start()]
            suffix = text[found.end():found.end()+3]
            if (re.search(r"(?:是否|能否|有没有|要不要|需要|应当|必须|应该|如果|假设)[^,。]{0,4}$", prefix)
                    or re.match(r"(?:吗|么|与否|才行|才能|的话)",suffix)):
                continue
            if re.search(r"(?:不|未|没|没有|并非|尚未|不是)(?:完全|都|全部)?$",prefix):
                denied.add(term)
            else:
                affirmed.add(term)
    if affirmed & denied:
        return None, terms
    missing = [word for word in terms if word not in affirmed]
    if denied:
        return False, []
    return (None if missing else True), missing


def narrower_prompt(pending, message):
    """Keep the original proof and ask only about the outstanding part of a conjunction."""
    text = compact(message)
    if pending.get("basis")!="joint_requirements" or (
            NEGATIVE.search(text) or COMMANDS.search(text) or UNCERTAIN.search(text)
            or CHOICE_CONFLICT.search(text) or INTERROGATIVE.search(text)):
        return pending
    terms = pending["terms"]
    state, rest = requirement_check(text,terms)
    if state is None and len(rest)==1 and len(terms)==2:
        return pending | dict(terms=rest,question=pending["binary"]+"是否"+rest[0]+"？")
    return pending


def named_exception(pending, text):
    """Only accept an explicit answer to the predicate. A question is handled by the caller."""
    label = pending["binary"]
    if text.count(label)!=1:
        return "unclear",""
    left,right=text.split(label)
    if right and not re.fullmatch(r"(?:的|这一类|这种情况|会议|业务|项目|了|的情况)",right):
        return "unclear",""
    if re.search(r"不是不|并非不|不一定|未必|不是说|没说|未说明|没写",left):
        return "unclear",""
    if re.search(r"(?:不属于|不是|不算|并非|不)$",left):
        return "refine",pending["options"][1]
    if re.search("没有|不|未|无|没|非",left):
        return "unclear",""
    return "refine",pending["options"][0]


def reply_fact(pending, text):
    """'Still' after a lapsed period is not the conjunction 'or' in a choice."""
    if pending.get("ordered_action"):
        text = re.sub(r"((?:过了|超过)(?:规定的?)?(?:期限|时限)|期限已过|逾期),?还是(?=没|未|不)",r"\1仍",text)
    return text


def bound_reply(pending, message):
    """Only parse the type that the verified question requested. Do not infer the answer."""
    if pending.get("measure"):
        from . import measurements
        return measurements.reply(pending,message)
    text=reply_fact(pending,positive_part(compact(message)))
    labels=pending["options"]
    if (len(text)>100 or COMMANDS.search(text) or NEW_GOAL.match(text)
            or INTERROGATIVE.search(text) or "《" in text):
        return None
    if UNCERTAIN.search(text):
        return "unknown",""
    if CHOICE_CONFLICT.search(text):
        return "unclear",""
    if text in labels:
        return "refine",text
    if pending["slot"]=="subject" and (role:=stated_role(labels,text)):
        return "refine",role
    if flag:=pending.get("binary"):
        if pending.get("basis")=="aggravation":
            if re.search(r"未明确|未写|未认定|没有|不是|不属于|未提到|并非|不清楚",text) or text in {"否","没写","不是"}:
                return "unknown",""
            if flag in text and re.search("明确|写明|载明|认定|属于|确认",text):
                return "refine",labels[0]
            if flag in text and text!=flag:
                return "unclear",""
        if pending.get("basis")=="authorization":
            related=flag[-2:] in text or len(text)<=7
            if related and re.search(r"(?:还没|未|没有|尚未|没)(?:有|获得|得到|取得|拿到|获|办理)",text):
                return "refine",labels[1]
            if related and re.search(r"已(?:经)?(?:取得|拿到|获得|获|得到)",text) and not NEGATIVE.search(text):
                return "refine",labels[0]
            if text not in {"是","是的","对","有","否","没有","不是","还没有"}:
                return "unclear",""
        if text in {"是","是的","对","已出现","有","已经是了"}:
            return "refine",labels[0]
        if text in {"否","没有","没有出现","没到这步","还没到这一步","尚未进入","不是","还没有"}:
            return "refine",labels[1]
        if pending.get("basis")=="joint_requirements":
            state,_=requirement_check(text,pending["terms"])
            return ("refine",labels[0 if state else 1]) if state is not None else ("unclear","")
        if pending.get("basis") in {"subtype","purpose_test"}:
            return named_exception(pending,text)
        if pending.get("basis")=="presence":
            if re.search(r"(?:没有|未取得|不存在|无|没收取)"+re.escape(flag),text):
                return "refine",labels[1]
            if re.search(r"(?:有|存在|取得了?|获得了?)"+re.escape(flag),text) and not NEGATIVE.search(text):
                return "refine",labels[0]
            if flag in text:
                return "unclear",""
            return None
        if pending.get("basis")=="eligibility":
            if re.search(r"不具备|不符合|不满足|没有资格|未具备|未满足|未符合",text):
                return "refine",labels[1]
            if re.search(r"具备|符合|满足",text) and not NEGATIVE.search(text):
                return "refine",labels[0]
        if (act:=pending.get("ordered_action")) and "逾期" in flag:
            state=deadline_state(text,act)
            if state is not None:
                return "refine",labels[0 if state else 1]
        if re.search(r"(?:没|未|尚未|还没有)(?:有)?(?:被|收到)?(?:责令|要求)(?:我方|我们)?(?:限期)?(?:改正|整改)",text):
            return "refine",labels[1]
        if flag in text:
            prefix=text[:text.index(flag)]
            neg=re.search(r"(?:并非|不是|没有|还未|并未|未|没)(?:出现|发生|到|到达|构成|进入)?$",prefix)
            if re.search("不算|除外|不对",text[text.index(flag)+len(flag):]):
                return "unclear",""
            return "refine",labels[1 if neg else 0]
    kind=pending.get("basis")
    if kind=="accumulation":
        counts=re.findall(r"\d+(?:分|次|件|人)",text)
        if any(not all(v in label for label in labels) for v in counts):
            return "unclear",""
        words=re.findall("累计|累积|单次|一次",text)
        if len(words)==1 and not NEGATIVE.search(text):
            word={"累积":"累计","单次":"一次"}.get(words[0],words[0])
            hits=[s for s in labels if word in s.replace("单次","一次").replace("累积","累计")]
            if len(hits)==1:
                return "refine",hits[0]
    if kind=="start_event" and re.search(r"(?:未|没|没有|还没|并未|没有能)(?:收到|拿到|接到)",text):
        return "unclear",""
    match=stated(labels,text,kind)
    if match:
        return "refine",match
    return None


def business_reply(pending, message):
    """Parse a short answer locally; a complete new question is never an option click."""
    text = compact(message)
    if len(text)>100 or COMMANDS.search(text) or NEW_GOAL.match(text):
        return None
    if UNCERTAIN.search(text):
        return "unknown", ""
    if INTERROGATIVE.search(text):
        return None
    value = reply_fact(pending,positive_part(text))
    if CHOICE_CONFLICT.search(value):
        return "unclear",""
    if pending.get("proofs"):
        parsed=bound_reply(pending,value)
        if parsed or pending.get("measure"):
            return parsed
    if pending.get("predicate"):
        if value in {"是","是的","涉及","有关","相关"}:
            return "refine",pending["options"][0]
        if value in {"否","不是","不涉及","无关","没有关系","不相关"}:
            return "refine",pending["options"][1]
        if pending["predicate"] in value:
            if re.search(r"不涉及|无关|不相关|没有关系|未涉及|没涉及",value):
                return "refine",pending["options"][1]
            if re.search("涉及|有关|相关",value) and not NEGATIVE.search(value):
                return "refine",pending["options"][0]
    match = match_option(pending["options"],value)
    if match:
        return "refine",match
    if NEGATIVE.search(value) or any(k in value for keys in _keys(pending["options"]) for k in keys):
        return "unclear",""
    return None


def continuation(active, message):
    """Recover a scoped reply after a gap/timeout, or revisit a previously resolved choice."""
    if active.get("topic")!="query" or active.get("clarification") or not active.get("root"):
        return None
    text = compact(reply_text(active["root"],message))
    if not 2<=len(text)<=80 or INTERROGATIVE.search(text) or COMMANDS.search(text):
        return None
    prompt = active.get("resolved_scope")
    if prompt and (REVISIT.match(text) or text in prompt["options"] or text.endswith("呢")
                   or active.get("gap_reason") or active.get("retry_query")):
        state = business_reply(prompt,text)
        if state:
            return state,prompt
    if prompt:
        return None
    if not (active.get("gap_reason") in {"no_candidates","no_direct_evidence","unresolved_scope"}
            or active.get("retry_query") or active.get("recover_scope")):
        return None
    if (not individual(active["root"]) or not SUPPLEMENT.match(text)
            or UNCERTAIN.search(text) or NEW_GOAL.match(text) or CHOICE_CONFLICT.search(text)):
        return None
    # A declarative reply after an interrupted turn must share a meaningful phrase with the
    # actual question or provide an event location. Don't join unrelated short sentences.
    root = compact(active["root"])
    cleaned = re.sub(r"我们是|我们|这次|这个|的是|我想|申请人|我在|只是|这里|属于|事发地|可以|民航|航空|负责|请问|补充|情况", "", text)
    overlap = any(cleaned[i:i+2] in root for i in range(len(cleaned)-1))
    location = bool(re.search(r"发生|事发|事件",root) and EVENT_PLACE.search(event_places(text)))
    if not (overlap or location or text.startswith(("补充","问的是","只问","我指的是"))):
        return None
    return ("refine",text),dict(slot="location" if location else "operation",options=[])
