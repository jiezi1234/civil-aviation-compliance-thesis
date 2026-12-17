"""Literal predicates, embedded commands and fine expressions. No evaluation dependencies."""
import re
from decimal import Decimal
import unicodedata

import caac_action_scope as sc
import caac_actions as actions
import caac_role_time as clock

NUM = r"(?:[0-9０-９]+(?:[.．][0-9０-９]+)?|[零〇一二两三四五六七八九十百千万亿]+?)"
VALUE = rf"{NUM}\s*(?:亿元|万元|千元|元|倍|％|%)"
MONEY = re.compile(rf"(?P<head>并处以|并处|处以|处)(?P<body>(?:人民币)?(?:不超过|不低于)?"
                   rf"(?:(?P<basis>[^，,。；;：:\n\d]{{1,32}}?(?:金额|货值|所得|收入|价款)(?:的)?))?"
                   rf"(?P<first>{VALUE})(?P<op>以上|以下|以内|至|到|—|-)?"
                   rf"(?:(?P<second>{VALUE})(?P<end>以下|以内)?)?)(?:的)?(?P<tail>罚款)")
# "组织" followed by a document operation has a different scope from a coordination.
COMPOUND = re.compile(r"组织(?:修改|修订|制定|编制|修编)(?=(?:《|[^，,。；;：:\n]{0,16}(?:手册|预案|方案|计划|标准|规程|制度|规定|办法|细则|大纲)))")
NOMINAL = re.compile(r"开展(?P<object>自查|检查|审查|评估|调查|核查|培训|演练|检测)(?=$|[，,。；;：:\n])")
PROHIBITION = re.compile(r"不准|不得|严禁|禁止")
PERMISSION = re.compile(r"(?:可以|有权)(?P<verb>划设|设立|设置|申请|调整|撤销|决定|指定|选择)")
PERIOD = re.compile(r"(?P<metric>(?:最大|最短|最小|最长)?(?:时间)?(?:间隔|周期|期限|时长))"
                    r"(?P<modal>不得|不应当|不应)(?P<verb>超过|少于|低于|大于|小于)"
                    rf"(?P<term>(?P<n>{NUM})(?P<unit>个月|个工作日|小时|分钟|日|天|月|年|周))(?=$|[，,。；;\n])")
ORDER_ALT = re.compile(r"责令(?:限期|立即)?(?:改正|整改|停止[^，,。；;或]{1,12})(?:或者|或)"
                       r"(?P<other>停止|暂停|关闭|撤销|吊销|取消|限制)[^，,。；;\n]+")
TYPES = {"警告":"警告","责令":"责令","没收":"没收","吊销":"吊销","撤销":"撤销","暂扣":"暂扣",
         "罚款":"罚款","并处":"罚款","处以":"罚款","并处以":"罚款","处":"罚款","暂停":"暂停","停止":"停止"}
NEGATIVE = re.compile(r"(?:不|未|免|免于|免予|免除|不得|不再|不予|未予|无需|禁止|不应当|应当不)(?:给予|予以|作出)?$")
CODES = {"开展":"CONDUCT","确保":"ENSURE","处":"IMPOSE","并处以":"IMPOSE_ADDITIONAL",
         "警告":"WARN","吊销":"REVOKE_LICENSE","暂扣":"SUSPEND_LICENSE","划设":"DESIGNATE"}


def number(t):
    t=unicodedata.normalize("NFKC",t)
    if re.fullmatch(r"\d+(?:\.\d+)?",t):
        return Decimal(t)
    if "亿" in t or not re.fullmatch(NUM,t) or re.search(r"[百千万][一二三四五六七八九两]$",t):
        return None
    n=clock.number(t)
    return Decimal(n) if n is not None else None


def quantity(term):
    # Chinese place values belong to the whole numeral: 十万零五千元 is 105000 yuan.
    if re.fullmatch(r"[零〇一二两三四五六七八九十百千万]+元",term):
        n=number(term[:-1])
        return ("元",n) if n is not None else None
    m=re.fullmatch(rf"({NUM})\s*(亿元|万元|千元|元|倍|％|%)",term)
    if not m:
        return None
    n=number(m[1])
    if n is None:
        return None
    unit=unicodedata.normalize("NFKC",m[2])
    factor={"元":1,"千元":1000,"万元":10000,"亿元":100000000}
    return ("元" if unit in factor else unit, n*factor.get(unit,1))


def fine(seg,focus):
    """Resolve a single local fine. Keep the basis for multipliers, never turn them into yuan."""
    t=seg["text"]
    x,y=focus["start"]-seg["start"],focus["end"]-seg["start"]
    matches=[m for m in MONEY.finditer(t) if any(m.start(k)<=x<y<=m.end(k) for k in ("head","tail"))
             and t[max(0,m.start()-1):m.start()] not in ("住","各","此","该","一","用","支")]
    if len(matches)!=1:
        return None
    m=matches[0]
    result=dict(expression=sc.evidence(seg,*m.span()),head=sc.evidence(seg,*m.span("head")),
                amount=sc.evidence(seg,*m.span("body")),status="review")
    if m["basis"]:
        result["basis"]=sc.evidence(seg,*m.span("basis"))
    first=quantity(m["first"])
    second=quantity(m["second"]) if m["second"] else None
    if not first or (m["second"] and not second):
        return result
    unit,lo=first
    if (m["basis"] and unit=="元") or (unit in ("倍","%") and not m["basis"]):
        return result
    lower=upper=None
    op=m["op"]
    prefix=m["body"].removeprefix("人民币")
    if NEGATIVE.search(t[:m.start()]):
        result["negation"]=True
        return result
    if op and prefix.startswith(("不超过","不低于")):
        return result
    if second:
        if second[0]!=unit or lo>second[1] or prefix.startswith(("不超过","不低于")):
            return result
        if not ((op=="以上" and m["end"]) or op in ("至","到","—","-")):
            return result
        lower,upper=lo,second[1]
    elif op in ("以下","以内") or (not op and prefix.startswith("不超过")):
        upper=lo
    elif op=="以上" or (not op and prefix.startswith("不低于")):
        lower=lo
    elif not op:
        lower=upper=lo
    else:
        return result
    result.update(status="parsed",unit=unit,lower=format(lower,"f") if lower is not None else None,
                  upper=format(upper,"f") if upper is not None else None)
    return result


def position(seg,f):
    raw=f["fact"]
    proof=raw["source_span"]
    off=seg["start"]
    lo,hi=proof["start"]-off,proof["end"]-off
    if (proof["unit_id"]!=seg["unit_id"] or proof["body_sha256"]!=seg["body_sha256"]
            or not 0<=lo<hi<=len(seg["text"]) or seg["text"][lo:hi]!=raw["quote"]):
        raise ValueError("Unverified source quote")
    if "action" in f:
        h=f["action"]["focus"]
        a,b=h["start"]-off,h["end"]-off
        if not (lo<=a<b<=hi and seg["text"][a:b]==h["text"]==raw["focus"]):
            raise ValueError("Unverified predicate")
        return a,b
    # Recover a repeated predicate only when one occurrence follows a modal and
    # ends the finite clause. Attributive and noun-internal uses are ineligible.
    if raw["kind"] in actions.NORM:
        starts=actions.occurrences(raw["quote"],raw["focus"])
        if len(starts)>1:
            valid=[]
            for a in starts:
                b=a+len(raw["focus"])
                left=raw["quote"][:a]
                if (re.search(r"(?:必须|应当|不得|可以)(?:按(?:照)?[^，,；;。\n]{1,28}(?:规则|规定|要求|程序))?$",left)
                        and re.match(r"$|[，,。；;]",raw["quote"][b:])):
                    valid.append((lo+a,lo+b))
            if len(valid)==1:
                return valid[0]
    elif raw["kind"]=="范围":
        hits=[m for m in PERMISSION.finditer(raw["quote"]) if m["verb"]==raw["focus"]
              and not re.match(r"的|时|后|范围",raw["quote"][m.end():])
              and not re.search(r"的(?:区域|范围|人员|单位|情形)",raw["quote"][m.end():])]
        if len(hits)==1 and not re.search(r"不$|未$|不得|不可以|不应|除非|是否|不属于|不能",raw["quote"][:hits[0].start()]):
            return lo+hits[0].start("verb"),lo+hits[0].end("verb")
    return None


def propose(seg,f):
    """Position changes remain in the original quote; no label or sample-specific rules."""
    pos=position(seg,f)
    if pos is None:
        return
    x,y=pos
    raw=f["fact"]
    kind,verb=raw["kind"],raw["focus"]
    t=seg["text"]
    branch=f.get("action",{}).get("branch")
    lo=raw["source_span"]["start"]-seg["start"]
    hi=raw["source_span"]["end"]-seg["start"]
    reason=None
    if "action" not in f:
        reason="permission" if kind=="范围" else "repeated_predicate"
        kind="要求"
    elif not branch:
        if kind=="后果" and verb in ("罚款","处","处以","并处"):
            m=fine(seg,f["action"]["focus"])
            if m and not m.get("negation") and m["head"]["text"]!=verb:
                a,b=m["head"]["start"]-seg["start"],m["head"]["end"]-seg["start"]
                if lo<=a<b<=hi:
                    x,y,reason=a,b,"fine_head"
        elif kind=="后果" and re.search(r"(?:^|[，,；;。])(?:不准|严禁|禁止|不得)$",t[lo:x]) and not re.search(
                r"^[^。；;，,]*?(?:的|时|后)(?:[，,；;。]|$)",t[y:hi]) and verb not in TYPES and not raw["recipients"]:
            kind,reason="要求","explicit_prohibition"
        elif kind=="要求":
            for regex,rule in ((COMPOUND,"compound"),(NOMINAL,"governing_verb")):
                for m in regex.finditer(t,lo,hi):
                    if not (m.start()<=x<y<=m.end()) or actions.function(t,m.start(),m.end(),actions.list_ranges(t)):
                        continue
                    if (re.search(r"(?:由|对|的|组织机构|有关|责令|申请|对其)$",t[lo:m.start()])
                            or re.match(r"[^，,。；;：:\n]{0,26}(?:的|时|后)(?:[，,；;。]|$)",t[m.end():hi])):
                        continue
                    if rule=="compound" and verb in ("组织",m[0][2:]):
                        x,y,reason=m.start(),m.end(),rule
                    if rule=="governing_verb" and verb==m["object"]:
                        x,y,reason=m.start(),m.start("object"),rule
    return dict(target=f["target"],a=x,b=y,word=t[x:y],branch=branch,kind=kind,reason=reason)


def extra(seg,f,pos):
    """Separate a new, overt obligation or interval limit. Never split an order's content."""
    if pos["branch"]:
        return
    t=seg["text"]
    end=f["fact"]["source_span"]["end"]-seg["start"]
    start=pos["b"]
    if pos["kind"]=="后果":
        # Parallel sanctions must have a separate predicate. Limit discovery to the
        # same verified quote, with no jump across a new branch or a nested command.
        for m in re.finditer(r"[，,](?P<verb>并处以|并处|处以|没收|吊销|暂扣|责令)",t[start:end]):
            x=start+m.start("verb")
            y=start+m.end("verb")
            if (pos["word"] not in TYPES or re.search(r"[；;。！？\n]|但|另由|改由|除外|的[，,]$",t[start:x])
                    or re.match(r"[^，,。；;]*的[，,。；;]",t[y:end])):
                continue
            if "处" in m["verb"]:
                term=MONEY.match(t,x,end)
                if not term or not re.match(r"$|[，,。；;]",t[term.end():end]):
                    continue
            elif not re.match(r"[^，,。；;：:\n]{2,}",t[y:end]):
                continue
            yield dict(target=f["target"],kind="后果",word=m["verb"],a=x,b=y,branch=None,
                       reason="parallel_sanction")
        return
    if pos["word"]=="开展":
        right=t[start:end]
        m=re.match(r"[^，,。；;：:\n]{1,28}[，,](?:并|并且)?(?P<verb>确保)(?!的|其的)(?=[^，,。；;\n]{2,})",right)
        if m and not re.search(r"为了|以便|以确保|以期|用于|有利于|[的时后][，,]",m[0]):
            yield dict(target=f["target"],kind="要求",word=m["verb"],a=start+m.start("verb"),
                       b=start+m.end("verb"),branch=None,reason="coordinated_duty")
    for m in PERIOD.finditer(t,start,end):
        if not re.fullmatch(r"[^，,。；;：:\n]*[，,]",t[start:m.start()]):
            continue
        yield dict(target=f["target"],kind="要求",word=m["verb"],a=m.start("verb"),
                   b=m.end("verb"),branch=None,reason="independent_limit",
                   term=sc.evidence(seg,*m.span("term")),metric=m["metric"],limit=m["n"],unit=m["unit"])


def classify(seg,detail):
    head=detail["focus"]
    word=head["text"]
    event=dict(category=TYPES.get(word,"其他后果"),head=head,expression=detail["expression"])
    if word in ("没收","吊销","暂扣","撤销"):
        x=head["end"]-seg["start"]
        y=detail["clause"]["end"]-seg["start"]
        obj=re.match(r"[^，,。；;：:\n]+?(?=并处|并责令|并吊销|或者|$)",seg["text"][x:y])
        if obj:
            event["object"]=sc.evidence(seg,x,x+obj.end())
    if event["category"]=="罚款":
        money=fine(seg,head)
        if not money and word!="罚款":
            event["category"]="其他处置"
        if money:
            event["fine"]=money
    if word=="责令" and detail.get("command_content"):
        event["content"]=detail["command_content"]
        x=head["start"]-seg["start"]
        hit=ORDER_ALT.match(seg["text"],x)
        if hit:
            event["ambiguous"]=dict(alternative=sc.evidence(seg,*hit.span("other")),
                                    readings=["命令内容并列","处置动作并列"])
    return event


def embedded(t,outer,inner):
    """Only suppress an already extracted fragment of a literal predicate, never a new clause."""
    if (outer["target"]!=inner["target"] or outer["branch"] or inner["branch"] or
            outer["a"]>=inner["a"]):
        return False
    if outer["word"]=="责令" and inner["word"] in ("停止","改正","整改","暂停","关闭","恢复","退还"):
        return bool(re.fullmatch(r"(?:立即|限期|及时|马上)?",t[outer["b"]:inner["a"]]))
    if outer["word"] in ("处","处以","并处","并处以") and inner["word"]=="罚款":
        m=MONEY.match(t,outer["a"])
        return bool(m and m.span("head")== (outer["a"],outer["b"]) and m.span("tail")== (inner["a"],inner["b"]))
    if outer["word"]=="开展":
        m=NOMINAL.match(t,outer["a"])
        return bool(m and m.span("object")== (inner["a"],inner["b"]))
    if outer["word"]=="组织":
        m=COMPOUND.match(t,outer["a"])
        return bool(m and outer["b"]==inner["a"] and inner["b"]==m.end())
    return False
