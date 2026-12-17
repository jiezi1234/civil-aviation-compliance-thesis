"""Literal boundaries and purpose of temporal expressions. Never fabricate an interval."""
import re
import unicodedata

import caac_role_candidates as rc

UNITS = {"秒":"second", "分钟":"minute", "小时":"hour", "日":"day","天":"day","工作日":"workday",
         "日历日":"calendar_day", "周":"week","月":"month","个月":"month","季度":"quarter","年":"year"}
TEMPORAL = {"时间","状态时间","材料时间","内层时间","延续"}
INNER = re.compile(r"^(?:立即|及时|迅速|限期|尽快|[零一二三四五六七八九十\d]+[日天小时分钟]+内)?"
                   r"(?:完成|改正|整改|进入|离开|停业|停止|办理|报告|提交|提供|履行|清除|恢复|返还|撤离)")


def number(s):
    text = unicodedata.normalize("NFKC",s).replace("〇","零").replace("两","二")
    if text.isdecimal():
        return int(text)
    digits = "零一二三四五六七八九"
    if not text or not re.fullmatch("[零一二三四五六七八九十百千万]+", text):
        return None
    if all(c in digits for c in text):
        return int("".join(str(digits.index(c)) for c in text))
    total, chunk, last, digit = 0, 0, 10000, None
    for c in text:
        if c in digits:
            if digit not in (None,0):
                return None
            digit = digits.index(c)
        elif c=="万":
            if total or not (chunk or digit):
                return None
            total, chunk, last, digit = (chunk+(digit or 0))*10000, 0, 10000, None
        else:
            factor = {"十":10,"百":100,"千":1000}[c]
            if factor>=last or (digit is None and factor!=10):
                return None
            chunk += (digit or 1)*factor
            last, digit = factor, None
    return total+chunk+(digit or 0)


def structured(text, role="时间", verb=""):
    data = dict(source_text=text, purpose={"材料时间":"coverage", "状态时间":"condition",
                "内层时间":"embedded", "延续":"continuation"}.get(role,"deadline"), kind="unspecified")
    if role=="时间":
        if re.search("保存|保管|留存|存储",verb) and not re.search(r"内|之前|前$",text):
            data["purpose"]="retention"
        if "有效" in text or "有效" in verb:
            data["purpose"]="validity"
        if re.search("每|定期",text):
            data["frequency"]="每年" if "每年" in text else text
            if not text.endswith(("前","内","以前")):
                data["purpose"]="frequency"
    if text in ("立即","马上"):
        data["kind"]="immediate"
    elif text in ("及时","迅速","尽快"):
        data["kind"]="timely"
    date = re.search(r"("+rc.NUMBER+r")月("+rc.NUMBER+r")日",text)
    if date:
        data["calendar"] = dict(month=number(date[1]), day=number(date[2]))
    matches = list(re.finditer("("+rc.NUMBER+r")\s*(?:个\s*)?("+"|".join(sorted(UNITS,key=len,reverse=True))+")",text))
    if len(matches)==1 and not date and not re.search(r"[.．\-~至到]\s*"+rc.NUMBER,text):
        m = matches[0]
        value = number(m[1])
        if value is not None:
            data.update(value=value,unit=UNITS[m[2]])
            if role=="时间" and data["purpose"]!="frequency":
                data["kind"]="elapsed"
        anchor = text[:m.start()]
        if re.search(r"之日起|之日|后|起$",anchor):
            data["anchor"] = anchor
            if re.search("或者|或",anchor):
                data["anchor_logic"] = "any"
    for marker, val in (("提前","advance"),("内","within"),("以前","before"),("前","before"),
                        ("不少于","at_least"),("至少","at_least"),("不超过","at_most"),("近","past")):
        if (marker in ("内","前","以前") and text.endswith(marker)) or text.startswith(marker):
            data["direction"]=val
            break
    return data


def classify(text, x, y, verb, pos, end, role, containers):
    """Return semantic role and (when present) the host evidence for a subordinate time."""
    word = text[x:y]
    if word in ("继续","仍","仍然"):
        return "延续", None
    if end<=x and verb in ("责令","要求","通知","命令","督促","指令") and not re.search(
            "[，,。；：\n]",text[end:x]):
        child = INNER.match(text[y:])
        if child:
            return "内层时间",(x,y+child.end())
    for kind, bounds in (("材料时间",containers["材料"]),("状态时间",containers["条件"])):
        for lo,hi in bounds:
            if lo<=x and y<=hi and (kind=="材料时间" or (lo,hi)!=(x,y)
                                    or re.search("不足|未满|以上|以下|少于",word)):
                return kind,(lo,hi)
    proposed = rc.purpose(text,x,y,"时间")
    if proposed!="时间":
        return proposed,None
    return role,None


def time_boundaries(t,x,y):
    """Include a governing preposition and anchor. Avoid joining unrelated clauses."""
    if x and t[x-1]=="于" and re.match("每|[０-９0-9]",t[x:y]):
        x -= 1
    for m in rc.CLOCK.finditer(t):
        if m.start()<=x and y<=m.end() and m[0].endswith("内") and re.match(r"在|自|从",m[0]):
            return m.span()
    return x,y
