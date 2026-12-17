"""Extract complete trigger sets. All intervals are document-unit offsets, end-exclusive."""
import re
import unicodedata

import caac_action_scope as sc
import caac_role_time as clock

NUMBER = re.compile(r"[（(]([一二三四五六七八九十百]+|[0-9０-９]+|[a-zA-Z])[）)]")
# A connective inside the body of an item is not an outer list operator.
TRIGGER = re.compile(r"(?P<all>同时(?:具备|符合|满足)|(?:具备|符合|满足))?"
                     r"(?:有|出现|存在|遇到)?(?:以下|下列)(?P<count>[一二两三四五六七八九十\d]+项)?"
                     r"(?P<both>全部|各项)?(?P<any>任一项|任一|任何一种|任意一种)?"
                     r"(?:情形|情况|行为|条件)(?P<one>之一|中的任一项|中任意一项)?(?:的|时)?")
END = re.compile(r"[。！？]|(?<!\d)\.(?!\d)")
BREAK = re.compile(r"[。！？；;\n]|(?<!\d)\.(?!\d)")


def ordinal(raw):
    n=unicodedata.normalize("NFKC",raw)
    if len(n)>6:
        return "invalid",None
    if n.isdecimal():
        return "decimal",int(n)
    if n.isascii() and n.isalpha():
        return "letter",ord(n.lower())-96
    return "han",clock.number(n)


def numbered(seg,colon):
    """Require a complete run 1..n. Refuse truncated, nested and mixed lists."""
    t=seg["text"]
    stop=END.search(t,colon+1)
    if not stop or re.match(r"\s*[（(][一二三四五六七八九十百\dA-Za-z]+[）)]",t[stop.end():]):
        return None
    end=stop.start()
    marks=list(NUMBER.finditer(t,colon+1,end))
    if not 2<=len(marks)<=100 or t[colon+1:marks[0].start()].strip():
        return None
    seq=[ordinal(m[1]) for m in marks]
    if len({k for k,n in seq})!=1 or [n for k,n in seq]!=list(range(1,len(seq)+1)):
        return None
    items=[]
    for i,m in enumerate(marks):
        right=marks[i+1].start() if i+1<len(marks) else end
        if i+1<len(marks):
            sep=re.search(r"[；;]\s*$",t[m.end():right])
            if not sep:
                return None
            right=m.end()+sep.start()
        part=t[m.end():right]
        word=part.strip()
        if not word or re.search(r"[；;：:]|[（(][一二三四五六七八九十\dA-Za-z]+[）)]",word):
            return None
        a=m.end()+len(part)-len(part.lstrip())
        b=a+len(word)
        items.append(dict(number=sc.evidence(seg,*m.span()),term=sc.evidence(seg,a,b)))
    if len({item["term"]["text"] for item in items})!=len(items):
        return None
    return items


def headings(seg):
    """Return list headings with explicit logic; ambiguous headings are marked for review."""
    t=seg["text"]
    for colon in re.finditer(r"[：:]\s*(?=[（(])",t):
        a=max((m.end() for m in BREAK.finditer(t,0,colon.start())),default=0)
        hits=list(TRIGGER.finditer(t,a,colon.start()))
        if not hits:
            continue
        hit=hits[-1]
        all_required=bool(hit["both"] or (hit["all"] or "").startswith("同时"))
        logic="unresolved"
        if len(hits)==1 and all_required!=bool(hit["one"] or hit["any"]):
            logic="all" if all_required else "any"
        # A monetary upper bound such as “五万元以下” is not another list.
        if (re.search(r"(?:无|没有|除|不|非|未|不予|不必|仅当不)$",t[a:hit.start()]) or
                re.search(r"除外|另由|改由|(?<!元)以下|下列|[，,](?:但是|除|但|而)",t[hit.end():colon.start()])):
            logic="unresolved"
        items=numbered(seg,colon.start())
        if (not items or (hit["count"] and ordinal(hit["count"][:-1])[1]!=len(items)) or
                any(re.search(r"(?:但|除非|除外)$|[，,](?:但|另由|改由)",x["term"]["text"]) for x in items)):
            logic="unresolved"
        # A bare list headed by a modal describes duties, not trigger conditions.
        yield dict(logic=logic,start=a+seg["start"],stop=colon.start()+seg["start"],
                   cue=sc.evidence(seg,*hit.span()),items=items or [])


def inline(seg,conditions,parties):
    """Disjunctive, separately closed violation clauses with an explicit connector."""
    t,off=seg["text"],seg["start"]
    conditions=sorted(conditions,key=lambda d:d["start"])
    pieces=[]
    for left,right in zip(conditions,conditions[1:]):
        if not left["text"].endswith("的") or not right["text"].endswith("的"):
            continue
        a=left["start"]-off
        b=left["end"]-off
        c=right["start"]-off
        e=right["end"]-off
        if not (0<=a<b<=c<e<=len(t)):
            continue
        join=re.match(r"[，,]\s*(?:或者|或是|或)",t[b:e])
        if not join or b+join.end()<c:
            continue
        y=b+join.end()
        # Only subtract a complete, explicitly identified party prefix. Retain the
        # same participant when it occurs inside an actual predicate or noun.
        # On a longer chain the middle clause can itself include its connector.
        x=pieces[-1][3]["start"]-off if pieces and pieces[-1][1]==left else a
        for party in sorted(parties,key=lambda p:p["start"]):
            l,r=party["start"]-off,party["end"]-off
            if x<=l<r<b and t[x:l] in ("","、","和","以及","及"):
                x=r
        if not all(re.fullmatch(r"(?:未|不|拒不|擅自|违反|未按)[^。！？；;\n]{1,100}的",term)
                   for term in (t[x:b],t[y:e])):
            continue
        if re.search(r"[，,](?:或|以及|并且|但|而)|另由|改由|并由|除外",t[x:b]+t[y:e]):
            continue
        pieces.append((left,right,sc.evidence(seg,x,b),sc.evidence(seg,y,e),sc.evidence(seg,b,y)))
    if not pieces or any(u[1]!=v[0] for u,v in zip(pieces,pieces[1:])):
        return None
    old=[pieces[0][0]]+[x[1] for x in pieces]
    terms=[pieces[0][2]]+[x[3] for x in pieces]
    if (len({x["text"] for x in terms})!=len(terms)
            or re.search(r"[，,]\s*(?:或者|或是|或)$",t[:old[0]["start"]-off])
            or re.match(r"[，,]\s*或",t[old[-1]["end"]-off:])):
        return None
    return old,terms,[x[4] for x in pieces]


def assemble(action_ids,logic,terms,connectors,origin):
    gid=sc.graph.uid("group","conditions",action_ids,logic,connectors,terms)
    return dict(group_id=gid,axis="conditions",logic=logic,members=action_ids,
                alternatives=terms,connectors=connectors,origin=origin)
