"""Literal technical constraints. Never infer a responsible organization from a component."""
import re
from decimal import Decimal

# Technical text can contain version metadata and organizational responsibilities too.
TITLE = re.compile(r"适航标准|技术标准|技术规范|设计规范|适航规定")
COMPONENT = re.compile(r"(?:飞机|航空器|(?:每(?:一)?个(?:所要求的)?|所要求的)?(?:旅客|乘客|飞行机组)?(?:应急)?出口|"
                       r"(?:机腹型|尾锥型|侧面)出口|座椅|舱口|机身|客舱|舱门|机翼|起落架|发动机|螺旋桨)")
OPERATORS = {"等于或小于":"<=", "等于或大于":">=", "不得大于":"<=", "不得超出":"<=", "不得超过":"<=", "不大于":"<=", "不超过":"<=",
             "不得小于":">=", "不得少于":">=", "不小于":">=", "不少于":">=", "至少为":">=",
             "大于":">", "小于":"<", "多于":">", "少于":"<"}
NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
LIMIT = re.compile(r"(?P<metric>圆角半径|跨上距离|跨下距离|相邻出口的距离|并排座椅数|客座量|宽|高|尺寸|距离)?"
                   r"(?P<op>" + "|".join(OPERATORS) + r")\s*(?P<value>"+NUMBER+r")"
                   r"(?:\s*[×x]\s*(?P<other>"+NUMBER+r"))?\s*(?P<unit>毫米|厘米|千米|米|英寸|英尺|座|个|人)?")
TABLE = re.compile(r"(?m)^[ \t]*(?:[ABCIV]+\s*型\s*[0-9]+[ \t]*){2,}$")
CELL = re.compile(r"([ABCIV]+)\s*型\s*([0-9]+)")
RANGE = re.compile(r"客座量(?:为|是)([0-9]+)\s*至\s*([0-9]+)\s*座")


def technical(seg):
    return bool(TITLE.search(seg.get("title","")))


def objects(seg, fact):
    if not technical(seg) or fact["kind"] in ("引用","版本"):
        return []
    return [a for a in fact["actors"] if COMPONENT.fullmatch(a) and a in fact["quote"]]


def number(s):
    return str(Decimal(s.replace(",","")))


def span(seg,a,b):
    return dict(unit_id=seg["unit_id"],body_sha256=seg["body_sha256"],
                start=seg["start"]+a,end=seg["start"]+b,quote=seg["text"][a:b])


def constraints(seg):
    """Return literal observations, never a decontextualized applicable rule."""
    if not technical(seg):
        return []
    text = seg["text"]
    rows = []
    def add(kind, start, end, **props):
        a = text.rfind("\n",0,start)+1
        b = text.find("\n",end)
        if b < 0:
            b = len(text)
        opening = re.match(r"\(\d+\)\s*([ABCIV]+)\s*型此型应急出口",text[a:b])
        if opening:
            props["object_type"]=opening[1]
        rows.append(dict(kind=kind,evidence=span(seg,start,end),line=span(seg,a,b),
                         review_status="pending", **props))

    for m in LIMIT.finditer(text):
        metric, op, value, other, unit = m.groups()
        # No free-standing comparisons, article numbers, dates or partial numeric literals.
        if not unit and metric != "并排座椅数":
            continue
        if not unit and text[m.end():m.end()+1] not in ("","。","，","；","、","\n"):
            continue
        if re.search(r"(?:不|不得|等于或|等于或是)$",text[:m.start()]):
            continue
        if not metric and re.search(r"客座量\([^（）()]+\)$",text[:m.start()]):
            metric = "客座量"
        values = [number(value)] + ([number(other)] if other else [])
        add("dimension" if other else "comparison",m.start(),m.end(),metric=metric,
            operator=OPERATORS[op],values=values,unit=unit or "座椅",
            role="condition" if metric=="客座量" else "limit_candidate")
    for m in RANGE.finditer(text):
        if int(m[1]) <= int(m[2]):
            add("range",m.start(),m.end(),metric="客座量",role="condition",operator="至",
                values=[m[1],m[2]],unit="座")
    for m in TABLE.finditer(text):
        header = text[:m.start()].rstrip().split("\n")[-1]
        if "最大许可乘客座椅数" not in header:
            continue
        cells = list(CELL.finditer(text,m.start(),m.end()))
        types = [c[1] for c in cells]
        if len(types)!=len(set(types)) or not set(types) <= {"A","B","C","I","II","III","IV"}:
            continue
        a = text.rfind(header,0,m.start())
        for c in cells:
            add("capacity",c.start(),c.end(),metric="每侧出口类型对应的最大许可乘客座椅数",
                object_type=c[1],operator="<=",values=[number(c[2])],unit="座",
                heading=span(seg,a,a+len(header)))
    # Preserve the text of the rule on unequal pairs as a candidate, including its scope.
    for m in re.finditer(r"[^。；\n]*座位数应基于[^。；\n]*较小的[。；]",text):
        add("smaller_of_pair",m.start(),m.end(),operator="min",metric="许可乘客座位数")
    return rows
