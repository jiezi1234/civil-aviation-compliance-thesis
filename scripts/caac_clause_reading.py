"""Validate one independent reading. Format repairs are recorded, never guessed from a gold set."""
from collections import Counter
from copy import deepcopy
import re

import caac_clause_meaning as schema
from caac_whole_tasks import sg, ensure

ALIASES = {"要求":"行为", "动作":"行为", "禁止":"行为", "原则":"说明",
           "适用":"范围", "频率":"时限", "下位行为":"子行为"}
MODAL = re.compile(r"^(应当|不得|不可|禁止|应|可以|必须|须|有权|严禁)(?:[.]{3,6}|…+)([\u3400-\u9fff]{2,})$")
EXEMPT = re.compile(r"(?:并非必须|不再需要|不需要|无需|无须|不必|毋须|免予|免于|不适用|不受)(?:再|另行)?$")
REPEATED_BRACKET = re.compile(r'(\[(?:\s*\d+\s*(?:,\s*\d+\s*)*)?\]\s*\])\](?=\s*,\s*\[\s*\d+\s*,\s*")')


def _payload(reply, edits):
    ensure(isinstance(reply,dict) and isinstance(reply.get("usage"),dict)
           and reply["usage"].get("finish")=="stop","incomplete_reply")
    raw=reply.get("text")
    try:
        return schema.inspect.parse(raw)
    except sg.Invalid:
        # Exactly one class of syntactic fault: surplus closing brackets between numbered rows.
        # Never substitute inside strings. No extraction from Markdown or truncated completions.
        if not isinstance(raw,str) or len(raw)>60000:
            raise
        fixed,n=REPEATED_BRACKET.subn(r"\1",raw)
        if not n:
            raise
        obj=schema.inspect.parse(fixed)
        edits.append(dict(i=None,field="parts",code="extra_closing_bracket",count=n))
        return obj


def _uses(row,edits):
    if not (type(row) is list and len(row)==4 and type(row[1]) is str):
        return
    kinds=[]
    for k in re.split(r"[+/、]",row[1]):
        s=k.strip()
        if re.fullmatch(r"情形[一二三四五六七八九十\d]*",s):
            s="条件"
        kinds.append(ALIASES.get(s,s))
    if all(k in schema.FUNCTIONS for k in kinds) and "+".join(kinds)!=row[1]:
        edits.append(dict(i=row[0],field="uses",code="function_alias",before=row[1],after=kinds))
        row[1]="+".join(kinds)


def _move(t,ls,x,requested,edits):
    """Only a unique verb inside an exact phrase starting in the claimed piece can move."""
    i,h,b=x["i"],x.get("h"),x.get("b")
    if not isinstance(h,str) or not h.strip() or h in ls[i-1]["span"][2]:
        return
    modal=MODAL.fullmatch(h)
    if modal and not x.get("cue"):
        phrase,word=modal.groups()
        leaf=ls[i-1]["span"][2]
        if leaf.count(word)==1 and leaf.count(phrase)==1 and leaf.index(phrase)<leaf.index(word):
            x.update(h=word,cue=[i,phrase])
            edits.append(dict(i=i,field="h",code="explicit_modal_gap",before=h,after=word))
            return
    if not (isinstance(b,str) and len(h)>=2 and b.count(h)==1 and t.count(b)==1
            and not re.search(r"[。！？；;\r\n]",b)):
        return
    a=t.index(b)
    start=a+b.index(h)
    if not ls[i-1]["span"][0]<=a<ls[i-1]["span"][1]:
        return
    for leaf in ls:
        j=leaf["i"]
        if (j in requested and j!=i and leaf["items"]==ls[i-1]["items"] and
                leaf["span"][0]<=start<start+len(h)<=leaf["span"][1]):
            edits.append(dict(i=j,field="i",code="core_in_body",before=i,after=j))
            x["i"]=j
            return


def _adapt(t,ls,x,requested,edits):
    _move(t,ls,x,requested,edits)
    i=x["i"]
    def update(k,v,why):
        edits.append(dict(i=i,field=k,code=why,before=x.get(k),after=v))
        x[k]=v
    if x.get("k") in ("行为","子行为"):
        update("k","要求","kind_alias")
    if x.get("m") not in schema.MODES:
        update("m","未知","invalid_modality")
    for k in schema.ROLES:
        q=x.get(k)
        if isinstance(q,str) or (type(q) is list and len(q)==2 and
                (type(q[0]) is int or type(q[1]) is int)):
            update(k,[q],"singleton_role")


def _polarity(t,ls,a):
    """Reserve exemption and explicit prohibition separately from the model's modality."""
    e=a["event"]
    h=e["focus"]
    start=ls[a["i"]-1]["span"][0]
    before=t[max(start,h[0]-10):h[0]]
    cut=EXEMPT.search(before)
    if cut and not a["exemption"]:
        left=h[0]-len(cut[0])
        h=e["focus"]=sg.span(t,left,h[1],t[left:h[1]])
        if a["body"][0]>left:
            a["body"]=h
        a["issues"].append("restored_negation")
    exempt=bool(schema.EXEMPT.match(h[2]) or re.match("不需要|并非必须",h[2]))
    a["exemption"]=exempt
    if exempt and e["mode"] in ("应","禁"):
        a["issues"].append("exemption_conflict")
        e["mode"]="未知"
    ban=re.search(r"(?:不得|严禁|禁止|不准|不允许|不可)(?:擅自|自行|直接|再)?$",before)
    explicit_ban=bool(ban or re.match("不得|严禁|禁止|不准|不允许|不可",h[2]))
    a["polarity"]="exempt" if exempt else "prohibited" if explicit_ban else "unspecified"
    if explicit_ban and not exempt and e["mode"] in ("应","可"):
        a["issues"].append("prohibition_conflict")
        e["mode"]="未知"
    a["issues"]=sorted(set(a["issues"]))


def read(t,index,reply,subset=None):
    ls=index["leaves"]
    requested=set(range(1,len(ls)+1)) if subset is None else set(subset)
    ensure(requested and all(type(i) is int and 1<=i<=len(ls) for i in requested),"Bad scope")
    edits=[]
    try:
        obj=_payload(reply,edits)
    except sg.Invalid:
        obj=None
    valid=type(obj) is dict and set(obj)=={"parts","acts"} and all(
        type(v) is list and len(v)<=500 for v in obj.values())
    rejected=[]
    if valid:
        obj=deepcopy(obj)
        counts=Counter(row[0] for row in obj["parts"] if type(row) is list and row and type(row[0]) is int)
        for row in obj["parts"]:
            _uses(row,edits)
        for x in obj["acts"]:
            if type(x) is dict and type(x.get("i")) is int and x["i"] in requested:
                _adapt(t,ls,x,requested,edits)
        # Discard all versions of a duplicate part, even if one of them is malformed.
        obj["parts"]=[r for r in obj["parts"] if not (
            type(r) is list and r and type(r[0]) is int and counts[r[0]]>1)]
        decoded=schema.decode(t,index,dict(reply,text=sg.pack(obj)),requested)
        for i,n in counts.items():
            if n>1:
                decoded["issues"].append(dict(i=i if i in requested else None,code="duplicate_fragment"))
    else:
        decoded=schema.decode(t,index,reply,requested)
    units={u["i"]:u for u in decoded["units"]}
    if valid:
        claimed=set()
        for n,x in enumerate(obj["acts"],1):
            i=x.get("i") if type(x) is dict else None
            if type(i) is not int or i not in requested:
                rejected.append(dict(i=None,row=n,code="unrequested_action"))
                continue
            try:
                h=schema.locate(t,ls,x.get("h"),i,local=True)
                a=next((a for a in units[i]["actions"] if a["original"]==h),None)
                ensure(x.get("k") in ("要求","后果"),"bad_kind")
                ensure(a is not None,"rejected_predicate")
                ensure(tuple(h) not in claimed,"duplicate_predicate")
                claimed.add(tuple(h))
                a["row"]=n
            except sg.Invalid as exc:
                rejected.append(dict(i=i,row=n,code=str(exc)))
    for u in units.values():
        for a in u["actions"]:
            _polarity(t,ls,a)
            ensure("row" in a,"Lost predicate provenance")
    decoded.update(repairs=edits,rejected=rejected,
                   digest=sg.digest(sg.pack(reply)),raw_count=len(obj["acts"]) if valid else None)
    return decoded
