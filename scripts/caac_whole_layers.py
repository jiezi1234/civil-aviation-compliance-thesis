"""Additional review-only structure for qualified parties and nested numbered conditions.

Takes a projected clause as input. No reference labels, action names, extractors, or test ids.
The deliberately separate view preserves all original roles and all conflicting readings.
"""
import re

from caac_whole_tasks import sg, ensure

# Only separate a restrictive relative clause where a group follows the qualifier.
# Splitting a lexical phrase on its final 的, or deleting an exclusion, is unsafe.
RESTRICT = re.compile(r"((?:申请|持有|取得|具备|符合|参加|办理|完成|从事)[^的和与及或、，,。；;（）()\n]{1,32}的)"
                      r"([^的和与及或、，,。；;（）()\n]{0,20}(?:人员|员|单位|企业|机构|组织|公司|部门|机关|运营人|申请人|持有人))")
INCLUDE = re.compile(r"[，,]\s*(包括但不限于|包括|含)([^。；;\n]+)")
NUMBERING = re.compile(r"(?:^|[。\n])\s*(?:[（(][一二三四五六七八九十0-9０-９]{1,3}[）)]|[⑴-⒇])")
IF = re.compile(r"^(?:如果|若|如遇|如有|如需)")
NEW_SECTION = re.compile(r"(?:\n|。)\s*(?:第.{1,12}[章节条]|[A-ZＡ-Ｚ][.．、])")
FORBIDDEN = re.compile(r"除外|不含|不包括|但不适用|以外|除非")
COORD = re.compile(r"[、或和及与]|或者|以及")
SEND = re.compile(r"(?:报(?:告|送|备)|提交|递交|移送|送交|呈报|通报|上报|反馈)")
TO_NEXT = re.compile(r"[，,]并(?:且)?(?:在[^。；，,向对将给由按]{1,16}(?:内|前|后))?")
LOCAL = re.compile(r"(?:在|于)([^。；，,：:\n]{2,34})(?:上|下|中|内|外|范围)")


def restricted(t, actor, conditions):
    """Return proof for the head, full qualification, and examples, without discarding any."""
    a=sg.span(t,*actor)
    m=RESTRICT.fullmatch(a[2])
    if m is None or FORBIDDEN.search(a[2]):
        return None
    compatible=[]
    for v in conditions:
        start,end,text=sg.span(t,*v)
        if not (start<=a[0] and a[1]<end and t[start:a[0]].strip() in {"对于","对","凡属","凡"}):
            continue
        more=INCLUDE.fullmatch(t[a[1]:end])
        if not more or FORBIDDEN.search(text):
            continue
        head=sg.span(t,a[0]+m.start(2),a[1],m[2])
        qualifier=sg.span(t,a[0],head[0],m[1])
        examples=sg.span(t,a[1]+more.start(2),end,more[2])
        compatible.append(dict(qualified=a,head=head,qualifier=qualifier,whole=v,examples=examples,
                               cue=more[1],head_alone_sufficient=False,state="review"))
    return compatible[0] if len(compatible)==1 else None


def nested(t,focus,conditions):
    """Recognize a local if-clause in a numbered subitem after a separate if-then paragraph."""
    h=sg.span(t,*focus)
    if len(conditions)!=2:
        return None
    p,q=sorted(sg.span(t,*z) for z in conditions)
    if not (p[1]<q[0] and q[1]<=h[0] and IF.match(p[2]) and IF.match(q[2])):
        return None
    gap=t[p[1]:q[0]]
    markers=[m for m in NUMBERING.finditer(gap)]
    if not (markers and re.match(r"^[，,]\s*则",gap) and
            not NEW_SECTION.search(gap) and not gap[markers[-1].end():].strip() and
            re.fullmatch(r"[，,]\s*[^，,。；;：:\n]{0,18}", t[q[1]:h[0]])):
        return None
    i=markers[-1]
    a=p[1]+i.start()+len(i[0])-len(i[0].lstrip("。 \n\t\r　"))
    b=p[1]+i.end()
    return dict(local=q,possible_parent=p,marker=sg.span(t,a,b,t[a:b]),
                alternatives=["local_only","parent_and_local"],inherited=None,state="review")


def preceding(t,h,cue,peers):
    """Recover only an explicit 对… prefix governing an uninterrupted list under one prohibition."""
    if not cue or cue[2] not in {"不得","不准","禁止","严禁","不应","不应当"}:
        return None
    prefix=t[:cue[0]]
    m=re.search(r"对[^，,。；;：:、（）()\n向由对]{1,20}$",prefix)
    if not m or "针对" in prefix[max(0,m.start()-1):] or "相对" in prefix[max(0,m.start()-1):]:
        return None
    members=[z for z in peers if z["mode"]=="禁" and z["cue"]==cue]
    if any(not z["actors"] or max(p[1] for p in z["actors"])!=m.start() or
           z["actors"]!=members[0]["actors"] for z in members):
        return None
    seq=sorted(z["focus"] for z in members)
    if len(seq)<2 or not (seq[0][0]==cue[1] and h in seq):
        return None
    if any(not COORD.fullmatch(t[p[1]:q[0]]) for p,q in zip(seq,seq[1:])):
        return None
    return dict(kind="shared_target",proof=sg.span(t,m.start(),m.end(),m[0]),governs=seq,
                state="review",adds_condition=False)


def directional(t,e,peers):
    """A reporting direction can be shared. Do not turn a coordination cue into a fact."""
    h=e["focus"]
    if not e["cue"] or not e["actors"] or e["recipients"] or not SEND.fullmatch(h[2]):
        return None
    candidates=[]
    for prior in peers:
        k=prior["focus"]
        if not (k[1]<h[0] and prior["cue"]==e["cue"] and prior["mode"]==e["mode"] and
                prior["actors"]==e["actors"] and len(prior["recipients"])==1 and
                SEND.fullmatch(k[2]) and TO_NEXT.fullmatch(t[k[1]:h[0]])):
            continue
        dest,=prior["recipients"]
        if not (e["cue"][1]<dest[0] and t[dest[0]-1]=="向" and dest[1]==k[0]):
            continue
        end=re.split("[，,。；;：:\n]",t[h[1]:],maxsplit=1)[0]
        if re.search(r"给|至|另|向|到|送达|除外|上级|有权|指定",end):
            continue
        candidates.append(dict(kind="possible_recipient",proof=dest,from_focus=k,
                               link=sg.span(t,k[1],h[0],t[k[1]:h[0]]),state="review",
                               adds_recipient=False))
    return candidates[0] if len(candidates)==1 else None


def limits(t,e,peers):
    h=sg.span(t,*e["focus"])
    cue=sg.span(t,*e["cue"]) if e["cue"] else None
    result=[]
    if not cue or cue[1]>h[0]:
        return result
    if e["mode"]=="禁":
        if x:=preceding(t,h,cue,peers):
            result.append(x)
        phrase=t[cue[1]:h[0]]
        if LOCAL.fullmatch(phrase) and not any(p[:2]==[cue[1],h[0]] for p in e["conditions"]):
            result.append(dict(kind="local_limit",proof=sg.span(t,cue[1],h[0],phrase),
                               state="review",adds_condition=False))
    if x:=directional(t,e,peers):
        result.append(x)
    return result


def view(c):
    t=c["source"]["span"][2]
    rows={}
    peers=[x["event"] for x in c["cards"]]
    for e in peers:
        for p in [e["focus"],e["cue"],*e["actors"],*e["recipients"],*e["conditions"]]:
            if p:
                sg.span(t,*p)
    for x in c["cards"]:
        e=x["event"]
        qualified=[r for p in e["actors"] if (r:=restricted(t,p,e["conditions"]))]
        layer=nested(t,e["focus"],e["conditions"])
        related=limits(t,e,peers)
        if qualified or layer or related:
            ensure(x["id"] not in rows,"Duplicate action")
            rows[x["id"]]=dict(qualified=qualified,conditional=layer,related=related,authority="review_only",
                               replaces_candidate=False)
    return rows
