"""Parse complete, anchored quantitative expressions. String decimals keep exact comparison boundaries."""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

from caac_source_graph import ensure, Invalid, span
from caac_rule_logic import cut, ident, sentence

DIGITS = "零一二三四五六七八九"
ZH = "零〇一二两三四五六七八九十百千万"
N = rf"(?:[0-9０-９]{{1,16}}(?:[.．][0-9０-９]{{1,8}})?|[{ZH}]{{1,12}}?)"
DURATION = r"(?:个?工作日|日历日|自然日|个?月|个?小时|分钟|秒|天|日|周|季度|年)"
UNIT = rf"(?:个?学时|{DURATION}|次|人次|人|千米|公里|毫米|厘米|米|英尺|万元|千元|亿元|元|[%％]|架次|架|座|公斤|千克|度|个?字)"
OP = {
    "gte": "不得少于 不得低于 不得小于 不少于 不低于 不小于 至少为 至少 最低为 以上 不应少于 不应低于 不应当少于 不应当低于 等于或大于 大于或等于 大于等于",
    "lte": "不得多于 不得高于 不得大于 不得超过 不超过 不多于 不高于 不大于 至多为 至多 最多为 最多 以下 以内 不应超过 不应当超过 小于或等于 等于或小于 小于等于",
    "gt": "超过 大于 高于 多于",
    "lt": "小于 低于 少于 不足 未满",
    "eq": "等于 恰好为",
}
CODE = {"lt":"LT","gt":"GT","lte":"LE","gte":"GE","eq":"EQ"}
OPS = {w:k for k,s in OP.items() for w in s.split()}
for plain,direction in (("高于","gte"),("大于","gte"),("多于","gte"),("小于","lte"),("低于","lte"),("少于","lte")):
    for link in ("或","或者"):
        OPS[plain+link+"等于"]=OPS["等于"+link+plain]=direction
BEFORE = "|".join(sorted(set(OPS)-{"以上","以下","以内"},key=lambda s:(-len(s),s)))
VERB = r"(?:组织|进行|检查|开展|举行|召开|实施|完成|更新|接受|报送|巡查|安排|考核|培训|办理|参加|提交|发布|审核|记录|检测|复查|维修|演练)"
BRIDGE = rf"(?:(?:集中|定期|统一)?{VERB}|保存|留存|保留|保持|保管|设置|配备|拥有|使用|提交|购置|租用|购买|租赁)"
PREFIX = re.compile(rf"(?P<op>{BEFORE})[ \t]*(?P<bridge>{BRIDGE}(?:(?:或是|或者|或){BRIDGE})?)?"
                    rf"(?P<value>{N})[ \t]*(?P<unit>{UNIT})")
SUFFIX = re.compile(rf"(?P<value>{N})[ \t]*(?P<unit>{UNIT})[ \t]*(?P<op>以上|以下|以内)")
PAIR = re.compile(rf"(?P<value>{N})[ \t]*(?P<unit>{UNIT})[ \t]*(?P<op>以上)[ \t]*"
                  rf"(?P<upper>{N})[ \t]*(?P<unit2>{UNIT})[ \t]*(?P<op2>以下|以内)")
FREQUENCY = re.compile(rf"(?P<min>至少)?每(?P<period>{N})?(?P<per>{DURATION})"
                       rf"(?:(?P<min2>至少|不少于)?(?P<verb>(?:集中|定期|统一)?{VERB})?"
                       rf"(?P<min3>至少|不少于)?(?P<n>{N})次)?")
# Keep time-to-event and time-since-event distinct. Never invent a starting event.
ELAPSED = re.compile(rf"(?P<anchor>(?:(?:自|从)|(?<![所存正现])在)[^。！？；;,，：:\n]{{1,36}}?(?:之日起|起|后|前)|"
                     rf"[^在自从()（）\d，,。！？；;：:\n]{{1,20}}?之日起|在|提前)?"
                     rf"(?P<value>{N})[ \t]*(?P<unit>{DURATION})(?P<post>之内|内|以前|前|之后|后)?")
UNSUPPORTED_LEFT = re.compile(r"(?:负|不|非|未|禁止|严禁|不得|不应|不应当|不足以|并非|无需|无须|不能|不得不|未必|不必|不得以|"
                              r"大约|将近|约|接近|大致|近|大于|小于|超过|低于|高于|少于|多于|[0-9０-９.．\-－+＋/／~～至到第]|[零一二两三四五六七八九十百千万])\s*$")
UNSUPPORTED_RIGHT = re.compile(r"\s*(?:[/／×*~～－\-±]|左右|(?:及)?(?:以上|以下|以内|以外)|[至到][0-9０-９一二三四五六七八九十]|半|余|多|"
                               rf"(?:零)?{N}\s*{DURATION}|[平方立]|每秒|元整以)")
SENSITIVE = re.compile(rf"(?:{BEFORE})\s*[-－+＋]?(?:[0-9０-９{ZH}半几数])|"
                       rf"{N}\s*{UNIT}(?:以上|以下|以内|内|至|到|~|～|－|-)|"
                       rf"每(?:半|[0-9０-９{ZH}]+)?(?:{DURATION}|个?学时)|{N}\s*个?学时|"
                       rf"{N}\s*(?:{UNIT}|万|千|亿)(?:及)?(?:以上|以下|至|到)|{N}\s*(?:至|到|[-~～])\s*{N}\s*{UNIT}")
# Counts of units and money stay in the same dimension. Never convert class hours to clock hours.
SCALE = {"万元":10000,"千元":1000,"亿元":100000000}
DISCRETE = {"次","人","人次","架","架次","座","个字","字"}
CANON = {"个学时":"学时","个字":"字","个月":"月","个小时":"小时","个工作日":"工作日","％":"%",**dict.fromkeys(SCALE,"元")}
DIGITAL = re.compile(r"(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,8})?")


def han(n):
    if n==0:
        return "零"
    if n>=10000:
        ensure(n<100000000,"unsupported_chinese_number")
        left,right=divmod(n,10000)
        return han(left)+"万"+("零" if 0<right<1000 else "")+(han(right) if right else "")
    raw=""
    for d,u in ((1000,"千"),(100,"百"),(10,"十"),(1,"")):
        v,n=divmod(n,d)
        if v:
            raw+=("" if not raw and v==1 and d==10 else DIGITS[v])+u
        elif raw and n and not raw.endswith("零"):
            raw+="零"
    return raw


def number(raw):
    s=unicodedata.normalize("NFKC",raw).replace("〇","零").replace("两","二")
    if DIGITAL.fullmatch(s):
        return Decimal(s)
    ensure(len(s)<=12 and re.fullmatch(r"[零一二三四五六七八九十百千万]+",s), "unsupported_number")
    n=block=0
    v=None
    for ch in s:
        if ch in DIGITS:
            v=DIGITS.index(ch)
        elif ch=="万":
            n=(block+(v or 0))*10000
            block,v=0,None
        else:
            block+=(1 if v is None else v)*{"十":10,"百":100,"千":1000}[ch]
            v=None
    value=n+block+(v or 0)
    ensure(han(value)==s, "ambiguous_chinese_number")
    return Decimal(value)


def decimal_string(x):
    s=format(x,"f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def amount(raw, unit):
    v=number(raw)
    ensure(unit not in DISCRETE or v==v.to_integral_value(),"fractional_count")
    # Shift exactly, without rounding values near an inclusive/exclusive boundary.
    if unit in SCALE:
        ensure(v.adjusted()<16,"amount_too_large")
        parts=v.as_tuple()
        v=Decimal((parts.sign,parts.digits,parts.exponent+len(str(SCALE[unit]))-1))
    return decimal_string(v),CANON.get(unit,unit)


def measure(text,m,kind):
    item=dict(span=cut(text,*m.span()),kind=kind,anchor=None,period=None,limits=[],issues=[])
    def proof(key):
        return cut(text,*m.span(key)) if m[key] else None
    def bound(op,number_key,unit_key,op_key):
        value,unit=amount(m[number_key],m[unit_key])
        item["limits"].append(dict(op=op,value=value,unit=unit,number=proof(number_key),
                                   unit_span=proof(unit_key),cue=proof(op_key)))
    if kind=="frequency":
        years=number(m["period"] or "一")
        ensure(years>0 and years==years.to_integral_value(), "invalid_period")
        item["period"]=dict(value=decimal_string(years),unit=CANON.get(m["per"],m["per"]),
                            span=cut(text,m.start("period") if m["period"] else m.start("per")-1,m.end("per")))
        if m["n"]:
            mins=[proof(s) for s in ("min","min2","min3") if m[s]]
            ensure(len(mins)<=1,"redundant_frequency")
            times,unit=amount(m["n"],"次")
            ensure(Decimal(times)>0, "invalid_frequency")
            item["limits"].append(dict(op="gte" if mins else "stated_count",value=times,
                unit=unit,number=proof("n"),unit_span=cut(text,m.end()-1,m.end()),cue=mins[0] if mins else None))
            item["issues"].append("period_basis_required")
        else:
            item["issues"].append("frequency_without_count")
            if re.match(rf"(?:{VERB})?{N}\s*(?:至|到|[-~～])",text[m.end():]):
                raise Invalid("frequency_range")
        return item
    if kind=="time":
        a,post=m["anchor"] or "",m["post"] or ""
        item["anchor"]=proof("anchor") if a and a not in ("在","提前") else None
        ensure(post or a.endswith("前") or a=="提前", "bare_duration")
        before=a.endswith("前") or a=="提前"
        if post in ("之内","内"):
            item["kind"]="before_window" if before else "within"
            bound("lte","value","unit","post")
        else:
            item["kind"]="before_offset" if before or post in ("前","以前") else "after_offset"
            bound("stated_offset","value","unit","post" if post else "anchor")
        if not item["anchor"]:
            item["issues"].append("anchor_missing")
        item["issues"].append("calendar_basis_required")
        return item
    if m.re==PREFIX and m["bridge"]:
        ensure(m["op"] in ("至少","至多","最多"),"ambiguous_bridge")
        item["predicate"]=proof("bridge")
        if "或" in m["bridge"]:
            item["issues"].append("shared_quantity")
    bound(OPS[m["op"]],"value","unit","op")
    if kind=="interval":
        bound(OPS[m["op2"]],"upper","unit2","op2")
        lo,hi=item["limits"]
        ensure(lo["unit"]==hi["unit"] and Decimal(lo["value"])<=Decimal(hi["value"]), "bad_interval")
    if m["op"] in ("以上","以下","以内"):
        item["issues"].append("endpoint_basis_review")
    return item


def discover(text):
    """Return nonoverlapping observations and unresolved text, never an unmarked partial number."""
    out,held=[],[]
    def overlap(i,j):
        return any(q["span"][0]<j and i<q["span"][1] for q in out+held)
    for kind,pat in (("interval",PAIR),("frequency",FREQUENCY),("comparison",PREFIX),
                     ("comparison",SUFFIX),("time",ELAPSED)):
        for m in pat.finditer(text):
            a,b=m.span()
            if overlap(a,b):
                continue
            if kind=="time" and not m["post"] and not (m["anchor"] or "").endswith(("前","提前")):
                continue
            try:
                ensure(not UNSUPPORTED_LEFT.search(text[max(0,a-12):a]),"partial_left")
                ensure(not re.search(r"(?:大于|小于|低于|高于|少于|多于|超过)\s*(?:或|或者|或是)\s*$",
                                     text[max(0,a-16):a]),"partial_comparator")
                ensure(not UNSUPPORTED_RIGHT.match(text[b:b+15]),"partial_right")
                # Do not treat a list ordinal, decimal fragment or thousands group as a quantity.
                ensure(not re.search(r"[0-9０-９][,，]\s*$",text[max(0,a-6):a]),"partial_number")
                if (kind=="time" and not m["anchor"]) or pat==SUFFIX:
                    ensure(not re.search(rf"{N}\s*{DURATION}\s*$",text[max(0,a-24):a]),"compound_duration")
                item=measure(text,m,kind)
                if re.search(r"(?:通常|原则上|一般|正常情况下)[^，。；,;：:\n]{0,18}$",text[max(0,a-25):a]):
                    item["issues"].append("qualified_default")
            except Invalid as ex:
                held.append(dict(span=cut(text,a,b),reason=str(ex)))
            else:
                out.append(item)
    for m in SENSITIVE.finditer(text):
        if not overlap(*m.span()):
            held.append(dict(span=cut(text,*m.span()),reason="unresolved_quantity"))
    return sorted(out,key=lambda x:x["span"]),sorted(held,key=lambda x:x["span"])


def compare(q, value=None, unit=None, *, period=None, anchor=None):
    """Literal arithmetic only. No legal outcome, calendar conversion or presumption about absent facts."""
    if value is None:
        return None
    ensure(type(value) in (int,str) and type(unit) is str, "invalid_observation")
    s=str(value)
    ensure(re.fullmatch(r"(?:0|[1-9][0-9]{0,24})(?:\.[0-9]{1,8})?",s),"invalid_observation")
    v=Decimal(s)
    ensure(unit not in DISCRETE or v==v.to_integral_value(), "fractional_count")
    if not q["limits"] or any(b["op"] not in CODE for b in q["limits"]):
        return None
    ensure(all(b["unit"]==unit for b in q["limits"]), "unit_mismatch")
    if q["period"] and period is None or q["anchor"] and anchor is None:
        return None
    ensure(period==q["period"] and anchor==q["anchor"], "wrong_window")
    if "anchor_missing" in q["issues"]:
        return None
    def relation(b):
        n=Decimal(b["value"])
        return dict(gt=v>n,gte=v>=n,lt=v<n,lte=v<=n,eq=v==n)[b["op"]]
    return all(map(relation,q["limits"]))


def direct_code(q,focus):
    if q["kind"]=="comparison" and len(q["limits"])==1:
        bound=q["limits"][0]
        start,end,_=bound["cue"]
        if start<=focus[0]<focus[1]<=end:
            return CODE[bound["op"]]
    return None


def binding(text,q,cards):
    """Bind only a sole head or an exact time span in the local clause. Leave competing heads unattached."""
    a,b,_=q["span"]
    lo,hi=sentence(text,q["span"],comma=True)
    candidates=[c for c in cards if lo<=c["event"]["focus"][0]<c["event"]["focus"][1]<=hi]
    owners=[c for c in candidates if direct_code(q,c["event"]["focus"])]
    if len(owners)==1:
        return owners,"comparator"
    if len(candidates)==1:
        card=candidates[0]
        e=card["event"]
        i,j,_=e["focus"]
        times=[p for p in e["times"] if p[0]<=a and b<=p[1] or a<=p[0] and p[1]<=b]
        if q["kind"]=="frequency" and re.match(r"(?:组织|开展|举行|实施|举办|安排)的",text[b:]):
            return [card],"embedded_frequency"
        if (times or (a<=i<j<=b and q["kind"]=="frequency")
                or abs(j-a)<=1 and text[min(j,a):max(j,a)].strip() in ("","在","为")
                or any(text.startswith(v,k) and k<=a<b<=k+len(v) for v in card["qualifiers"]
                       for k in [text.find(v,lo,hi)] if k>=0)):
            return [card],"clause"
    if not candidates and lo and re.fullmatch(r"(?:累计|总|共计)?(?:培训)?(?:时间|时长|学时|课时|期限|间隔|数量)(?:应当|应|须)?",text[lo:a]):
        if text[lo-1] in "，," and not text[b:hi].strip():
            start,_=sentence(text,[lo-1,lo-1],comma=True)
            prev=[c for c in cards if start<=c["event"]["focus"][0] and c["event"]["focus"][1]<=lo-1]
            if len(prev)==1 and not re.search(r"(?:但是|另由|其中|分别|或者|除外|不含|除非)",text[start:lo]):
                return prev,"trailing_measure"
    return candidates,"ambiguous_owner" if candidates else "owner_missing"


def measure_target(source,text,item,owner,reason):
    """Keep the host action and the measured subject separate, including subordinate predicates."""
    f=owner["event"]["focus"]
    a,b,_=item["span"]
    left,_=sentence(text,item["span"],comma=True)
    target=dict(kind="action",key=owner["id"],span=f)
    if reason=="embedded_frequency":
        hit=re.match(r"(?:组织|开展|举行|实施|举办|安排)(?=的)",text[b:])
        ensure(hit,"lost_subordinate")
        verb=cut(text,b,b+hit.end())
        target=dict(kind="embedded_action",key=ident("embedded",source,owner["id"],verb),span=verb)
        if f[1]<a and not re.search(r"[，,。；;]",text[f[1]:a]):
            target["prefix"]=cut(text,f[1],a)
    elif reason=="comparator" and left<a:
        raw=text[left:a]
        if re.fullmatch(r"[\u4e00-\u9fff]{1,32}",raw) and not re.search(r"应|不得|必须|如果|只要|第.+条",raw):
            metric=cut(text,left,a)
            target=dict(kind="metric",key=ident("metric",source,metric),span=metric)
    elif reason=="trailing_measure":
        target["name"]=cut(text,left,a)
        if f[1]<left-1:
            target["host_phrase"]=cut(text,f[0],left-1)
    return target


def observe(source,text,cards,groups=()):
    raw,held=discover(text)
    items={}
    for q in raw:
        owners,reason=binding(text,q,cards)
        nested=[(g,member) for g in groups if g["axis"]=="conditions" for member in g["expr"]["args"]
                if member["op"]=="atom" and member["span"][0]<=q["span"][0]<q["span"][1]<=member["span"][1]]
        if len(nested)==1:
            g,node=nested[0]
            if len(g["owners"])==1:
                owners=[c for c in cards if c["id"]==g["owners"][0]]
                reason="condition_member"
                q["target"]=dict(kind="condition",key=node["key"],span=node["span"],group=g["id"])
                q["issues"].append("nested_quantity_review")
                if re.search(r"半(?:年|月|天|小时)",node["span"][2]):
                    q["issues"].append("fractional_window_review")
        elif nested:
            reason="ambiguous_owner"
        if reason in ("ambiguous_owner","owner_missing"):
            held.append(dict(span=q["span"],reason=reason,candidates=[c["id"] for c in owners],observation=q))
            continue
        owner,=owners
        f=owner["event"]["focus"]
        if "target" not in q:
            q["target"]=measure_target(source,text,q,owner,reason)
        if reason=="embedded_frequency":
            q["issues"].append("subordinate_event")
        if owner["event"]["kind"]=="后果":
            q["issues"].append("sanction_scope_review")
        if owner["event"]["modality"]=="must_not" or re.search("不得|禁止",f[2]):
            if not direct_code(q,f):
                q["issues"].append("prohibition_period_review")
        if any(x[0]<=q["span"][0]<x[1] for k in ("conditions","exceptions","materials") for x in owner["event"][k]):
            q["issues"].append("embedded_limit")
        q.update(owner=owner["id"],binding=reason,code=direct_code(q,f))
        q["id"]=ident("quantity",source,q)
        items[q["id"]]=q
    return items,sorted(held,key=lambda x:x["span"])
