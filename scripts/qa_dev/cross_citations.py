"""Find literal article references without changing offsets in the archived text."""
from dataclasses import dataclass, replace
import re
import unicodedata

CN = r"[一二三四五六七八九十百千〇零两]+"
DIGITS = r"[0-9０-９]+"
DECIMAL = rf"{DIGITS}\s*[.．]\s*{DIGITS}"
NUMBER = rf"(?:{CN}|{DECIMAL}|{DIGITS})"
LABEL = rf"第\s*{NUMBER}\s*条"
ARTICLE = re.compile(LABEL)
NAME = re.compile(r"《(?P<title>[^《》\n]{2,90})》\s*(?:[（(](?P<code>[^()（）《》\n]{1,80})[）)]\s*)?$")
LOCAL = re.compile(r"本(?:规定|规则|办法|法|条例|细则|程序|规范|准则|规章|通告|标准|规程)\s*")
CHAPTER = re.compile(rf"(?:本[章节]|(?:{LOCAL.pattern})(?:第\s*{NUMBER}|[A-ZＡ-Ｚ])\s*[章节])")
PREFIX = re.compile(rf"(?P<root>{CHAPTER.pattern}|{LOCAL.pattern})(?:\s*的)?\s*$")
JOIN = re.compile(r"\s*(?:、|，|,|或(?:者)?|和|及|以及|与|至|到|[-—]{1,2})\s*")
# A later member of a list inherits the named instrument even if resolving that
# instrument fails. It must never become an unqualified reference to this file.
OTHER = re.compile(r"《|》|CCAR|附件\s*[一二三四五六七八九十0-9A-Z]|附录|修订为|修改为|改为|删去|删除|增加一条|"
                   r"更改为|原第|前述文件|(?:办法|规则|条例|规定|细则|标准|规程|条约|公约|法|本条|"
                   r"文件|通知|指南|决定|要求书|其他法规|法律|规章|手册|附件|合同|协议)(?:中|的)?$")
CUE = re.compile(r"(?:违反|参照|参见|遵守|依照|依据|根据|见|按照?|符合|满足|发生|具备|遇到|提交|适用|执行|承担|完成|对于|出现|采用|取得|"
                 r"除非|以及|不超过|相当于|等效于|依|所列|所述|所指|引用|适用于)$")
PREDICATE = re.compile(r"(?:所(?:规定|要求|指|述|列|称|确定|得|示|载)|规定|要求|关于|的(?:规定|要求|程序|限制)|"
                       r"中(?:的|规定|所)|另有规定|确定的|制定的|定义的|相应申请条件)")
MARK = rf"(?:{CN}|{DIGITS}|[a-zA-Zａ-ｚＡ-Ｚ]|[ivx]{{2,4}})"
PAREN = rf"[（(]\s*{MARK}\s*[）)]"
# Some technical standards place the address *inside* the article number
# (第25.121(b)条), or omit 第 on a second decimal address. Preserve the raw
# spelling as evidence and canonicalize only the lookup key.
UNPREFIXED = r"(?<![第a-zA-ZＡ-Ｚａ-ｚ0-9０-９.．])"
SHARED = rf"(?:第\s*|{UNPREFIXED}){DECIMAL}(?:{JOIN.pattern}(?:第\s*)?{DECIMAL})+\s*条"
CITATION = re.compile(rf"(?P<group>{SHARED})|"
                      rf"(?:第\s*(?P<regular>{NUMBER})|{UNPREFIXED}(?P<short>{DECIMAL}))"
                      rf"(?P<inside>(?:\s*{PAREN}){{0,3}})\s*条")
SUB = rf"(?:第\s*(?:{CN}|{DIGITS})\s*[款项目]|(?:第\s*)?{PAREN}(?:\s*[款项目])?)"
SERIES = rf"第?(?:{CN}|{DIGITS})(?:\s*(?:、|至|和|及)\s*(?:{CN}|{DIGITS}))+\s*[款项目]"
PART = re.compile(rf"\s*(?:{SERIES}|{SUB})")
INCOMPLETE = re.compile(rf"\s*(?:第?\s*[（(]|(?:第\s*)?{NUMBER}\s*[款项目]|第\s*{NUMBER}\s*至\s*第?{NUMBER}\s*[款项目])")
EXTENSION = re.compile(rf"\s*之\s*(?:{CN}|{DIGITS})")
MARKER = re.compile(rf"(?m)^[ \t　]*({PAREN})")
LETTER = r"[a-zA-Zａ-ｚＡ-Ｚ]"
LETTER_SCOPE = re.compile(rf"(?:第\s*)?[（(]\s*({LETTER})\s*[）)](?:\s*款)?"
                          rf"(?:\s*(?:第?\s*[（(]\s*({DIGITS})\s*[）)](?:\s*项)?|第\s*({DIGITS})\s*项))?")
NUM_ITEM = re.compile(rf"(?:(?:第\s*)?[（(]\s*({CN}|{DIGITS})\s*[）)]|第\s*({CN}|{DIGITS}))\s*项")
SINGLE = re.compile(rf"\s*(?:{NUM_ITEM.pattern}|{LETTER_SCOPE.pattern})")


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def qualifier_at(text, stop):
    """Return an original substring, or None if a partial parse would drop a restriction."""
    end = stop
    while True:
        match = PART.match(text,end)
        if not match and end>stop and (connector := JOIN.match(text,end)):
            match = PART.match(text,connector.end())
        if not match:
            break
        end = match.end()
        if end-stop>180:
            return None
    if INCOMPLETE.match(text,end):
        return None
    if end>stop and (connector := JOIN.match(text,end)) and INCOMPLETE.match(text,connector.end()):
        return None
    return text[stop:end]


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    label: str
    rule: str
    title: str = ""
    code: str = ""
    inside: str = ""


def bare(before,after,heading,same_part):
    """Demand local citation language. A matching number alone is never sufficient."""
    context = re.split(r"[。；;！？]",before)[-1]
    if OTHER.search(context) or re.search(r"[“”]",context) or before.endswith(("第","之","原","该")):
        return False
    if not before or before.endswith(("。","；",";","！","？")):
        return False
    if before==heading:
        return bool(re.match(rf"至{LABEL}所",after))
    if same_part or CUE.search(before) or PREDICATE.match(after):
        return True
    # Explicit adjacent members, e.g. 除提供第六条、第七条所规定的材料.
    return bool(re.match(rf"{JOIN.pattern}{LABEL}",after)
                and re.search(r"提供|提交|具备|依照|参照|根据|适用|遵守|符合|按照",context[-12:]))


def mentions(text, counts):
    """Identify the governing document once per citation list. Never interpolate a range."""
    first = ARTICLE.match(text.lstrip())
    heading = normalized(first[0]) if first else ""
    previous, end = None, -1
    for m in CITATION.finditer(text):
        before = text[:m.start()]
        if not before.strip():
            continue
        shared = re.findall(DECIMAL,m["group"] or "")
        label = "第"+(shared[0] if shared else m["regular"] or m["short"])+"条"
        part_number = normalized(label).partition(".")
        same_part = bool(part_number[1] and heading.startswith(part_number[0]+"."))
        if (m["short"] or shared) and not same_part:
            counts["unqualified_decimal"] += 1
            previous,end = None,m.end()
            continue
        if shared and (any(normalized(n).split(".")[0]!=part_number[0][1:] for n in shared)
                       or qualifier_at(text,m.end())!=""):
            counts["ambiguous_decimal_list"] += 1
            previous,end = None,m.end()
            continue
        inside = m["inside"] or ""
        item = None
        window = before[-220:]
        if name := NAME.search(window):
            item = Mention(m.start()-len(window)+name.start(),m.end(),label,"named",
                           name["title"],name["code"] or "",inside)
        elif local := PREFIX.search(window):
            kind = "chapter" if CHAPTER.fullmatch(local["root"]) else "internal"
            item = Mention(m.start()-len(window)+local.start(),m.end(),label,kind,inside=inside)
        elif end>=0 and JOIN.fullmatch(text[end:m.start()]):
            if previous and m.end()-previous.start<=300:
                item = Mention(previous.start,m.end(),label,"named" if previous.title else "listed",
                               previous.title,previous.code,inside)
            else:
                counts["unresolved_list"] += 1
        elif bare(normalized(before),normalized(text[m.end():m.end()+36]),heading,same_part):
            item = Mention(m.start(),m.end(),label,"bare",inside=inside)
        else:
            counts["no_local_cue"] += 1
        part = qualifier_at(text,m.end())
        previous = item
        end = m.end()+len(part or "")
        if item:
            yield item
            for n in dict.fromkeys(shared[1:]):
                if n!=shared[0]:
                    yield replace(item,label="第"+n+"条",rule="named" if item.title else "listed")
