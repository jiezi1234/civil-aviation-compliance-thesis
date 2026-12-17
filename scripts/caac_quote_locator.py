"""Local, source-verified quote locations. No inferred offsets across omitted text."""
import re

import caac_clause_structure as structure
import caac_actions as actions
import caac_action_scope as sc
import caac_evidence_links as ev

ARTICLE=re.compile(r"^\s*第[\d.一二三四五六七八九十百千万零]+\s*条\s*")
HEADER=re.compile(r"(?P<actor>[\u4e00-\u9fff]{1,25}?(?:机关|机构|部门|管理局|委员会|单位|企业|公司|执法人员|工作人员))"
                  r"(?P<when>(?:在|进行|开展|执行|实施|办理|行使|发现)[^。；;，,：:\n]{1,50}时)?"
                  r"[，,]?(?P<modal>应当|必须|可以|有权|不得)(?:依法|根据需要|依照规定)?"
                  r"(?:采取|履行|行使|开展|实施|执行|遵守)(?:下列|以下)(?:措施|义务|职责|工作|权力|权利|程序|任务|规定)")
SWITCH=re.compile(r"(?:^|[，,])(?:由|另由|改由|但|除非|其他|另有|其余)|另行|委托|交由|转由|应当|必须|不得|可以|方可|禁止"
                  r"|(?:^|[，,])[\u4e00-\u9fff]{1,14}?(?:单位|管理局|委员会|部门|机构|机关)(?:负责|自行|另|对|进行|实施)")
VERBS=r"说明|陈述|提交|出示|提供|报告|改正|纠正|补充|办理"
NESTED=re.compile(r"(?P<outer>要求|责令|通知|指令)(?:其|上述人员|当事人|有关单位)(?P<first>"+VERBS+r")")
DOC=re.compile(r"(?:账簿|单据|凭证|清单|证照|文件|表格|档案|记录|资料|报告|材料|证明|证书|许可证|手册|合同|通知|决定书|报表|台账|文书|图纸|》)$")
PERSON=re.compile(r"[^，,；;。或、]{1,24}(?:人员|代表|单位|个人|机构|企业|责任人)|当事人|申请人|承运人|经营人")
SCOPE=re.compile(r"在[^。；;，,：:\n]{1,25}(?:段|区|区域|范围内|区域内|场地|地点)[，,]"
                 r"[^，,。；;：:\n]{2,35}(?:区域|地段|范围内|位置|地点)$")


def piece(seg,a,b):
    return sc.evidence(seg,a-seg["start"],b-seg["start"])


def digestible(seg,ref):
    return (type(ref.get("start")) is int and type(ref.get("end")) is int and
            seg["start"]<=ref["start"]<ref["end"]<=seg["end"] and
            piece(seg,ref["start"],ref["end"])["text"]==ref["text"])


def literal(seg,word,within=None):
    """Return all exact occurrences, including overlaps. Never choose a first hit."""
    if not isinstance(word,str) or not word.strip():
        return []
    lo,hi=(0,len(seg["text"])) if within is None else (
        within["start"]-seg["start"],within["end"]-seg["start"])
    ev.check(0<=lo<hi<=len(seg["text"]),"Span outside target")
    return [sc.evidence(seg,x,y) for x,y in ev.occurrences(seg["text"],word,lo,hi)]


def frames(seg):
    """Only fully numbered, explicitly governed duty lists may create two-part evidence."""
    for frame in structure.hints(seg):
        if frame["kind"]!="duties" or not frame["items"]:
            continue
        h=frame["heading"]
        start=h["start"]
        article=ARTICLE.match(h["text"])
        lead=start+(article.end() if article else 0)
        heading=piece(seg,start,h["end"]+1)
        core=piece(seg,lead,heading["end"])
        m=HEADER.fullmatch(core["text"][:-1])
        actor=when=modal=None
        if m and not re.search(r"另由|改由|委托|以及|或者|及其|和|与|应当|必须",m["actor"]):
            actor=piece(seg,lead+m.start("actor"),lead+m.end("actor"))
            modal=piece(seg,lead+m.start("modal"),lead+m.end("modal"))
            if m["when"]:
                when=piece(seg,lead,lead+m.end("when"))
        for item in frame["items"]:
            term=item["term"]
            a,b=item["number"]["start"],term["end"]
            end=b-seg["start"]
            sep=re.match(r"\s*[；;。！？.]",seg["text"][end:])
            if not sep:
                continue
            whole=piece(seg,a,b+sep.end())
            yield dict(header=heading,core=core,number=item["number"],term=term,primary=whole,
                       actor=actor,when=when,modal=modal)


def split_quote(seg,quote,parts):
    """Match exact heading and one complete numbered item. Tolerate separator whitespace only."""
    if not isinstance(quote,str) or not quote.strip():
        return []
    q=quote.strip()
    found=[]
    for entry in parts:
        # Headers with and without an article label are distinct source spans.
        for key in ("header","core"):
            h=entry[key]
            if not q.startswith(h["text"]):
                continue
            suffix=q[len(h["text"]):].lstrip()
            item=entry["primary"]
            number=entry["number"]
            if not suffix.startswith(number["text"]):
                continue
            remainder=suffix[len(number["text"]):].lstrip()
            exact=piece(seg,entry["term"]["start"],item["end"])["text"]
            if remainder==entry["term"]["text"]:
                item=piece(seg,number["start"],entry["term"]["end"])
            elif remainder!=exact:
                continue
            ev.check(h["end"]<=item["start"],"Overlapping fragments")
            found.append(dict(entry,primary=item,header=h))
            break
    return found


def locate(seg,row,found,parts):
    """The raw row is still bound to its original candidate set. Never search other articles."""
    q,w=row["quote"],row["focus"]
    if (row["kind"] not in actions.NORM or not isinstance(w,str) or not w.strip()
            or not isinstance(row.get("cid",""),str) or not isinstance(row.get("branch",""),str)):
        return dict(state="held",reason="invalid_predicate")
    hits=literal(seg,q)
    if len(hits)>1:
        return dict(state="held",reason="repeated_quote")
    matched=split_quote(seg,q,parts)
    if len(matched)>1:
        return dict(state="held",reason="ambiguous_fragments")
    if not hits and not matched:
        return dict(state="held",reason="not_exact_fragments")
    entry=matched[0] if matched else None
    primary=entry["primary"] if entry else hits[0]
    container=entry["term"] if entry else primary
    selected=dict(row,quote=primary["text"])
    try:
        pos=actions.anchor(seg,selected,found,selected.get("cid",""),selected.get("branch",""))
    except ValueError as exc:
        result=dict(state="held",reason=str(exc))
        # A conflicting selector is not silently reassigned even when there is a literal alternative.
        possible=literal(seg,w,container)
        if len(possible)==1:
            result["literal_candidate"]=possible[0]
        return result
    focus=sc.evidence(seg,pos["a"],pos["b"])
    if focus["text"]!=w or not structure.within(container,focus):
        return dict(state="held",reason="outside_predicate")
    if entry and (not entry["modal"] or SWITCH.search(entry["term"]["text"])):
        return dict(state="held",reason="local_governor_uncertain")
    return dict(state="located",method="heading_item" if entry and not hits else "contiguous",
                focus=focus,primary=primary,frame=entry,position=pos)


def governs(seg,entry,fact):
    """Do not transfer an unconfirmed subject or an unrelated trigger across list items."""
    if (not entry["actor"] or not entry["modal"] or SWITCH.search(entry["term"]["text"])
            or not all(digestible(seg,entry[k]) for k in ("actor","modal","header","term"))):
        return False
    if fact["actors"]!=[entry["actor"]["text"]]:
        return False
    if not entry["when"]:
        return not fact["conditions"]
    condition=entry["when"]["text"]
    return fact["conditions"] in ([condition],[condition[len(entry["actor"]["text"]):]])


def inner_actions(seg,term):
    """Return exact command/content pairs, not every later verb in an item."""
    t=term["text"]
    for m in NESTED.finditer(t):
        tail=t[m.end("first"):]
        if SWITCH.search(tail) or re.search(r"[，,；;]|另由|转由|交由",tail):
            continue
        a=term["start"]
        outer=piece(seg,a+m.start("outer"),a+m.end("outer"))
        yield outer,piece(seg,a+m.start("first"),a+m.end("first"))
        for other in re.finditer(r"(?:或者|并且|或|并|、)("+VERBS+r")",tail):
            if re.search(r"另行|由|改由|依其要求",tail[:other.start()]):
                break
            yield outer,piece(seg,a+m.end("first")+other.start(1),a+m.end("first")+other.end(1))


def split_sequence(seg,term,pattern):
    """Split literal siblings only. A connector inside a title is never a split point."""
    t,a=term["text"],term["start"]
    left=0
    stack=[]
    pairs={"《":"》","（":"）","(":")","【":"】"}
    terms,glue=[],[]
    for m in re.finditer(r"[《》（）()【】]|"+pattern,t):
        if m[0] in pairs:
            stack.append(pairs[m[0]])
        elif m[0] in pairs.values():
            if not stack or stack.pop()!=m[0]:
                return [],[]
        elif not stack:
            if m.start()==left:
                return [],[]
            terms.append(piece(seg,a+left,a+m.start()))
            glue.append(m[0])
            left=m.end()
    if stack or left==len(t):
        return [],[]
    terms.append(piece(seg,a+left,term["end"]))
    if len({x["text"] for x in terms})!=len(terms):
        return [],[]
    return terms,glue


def addressees(seg,term,outer):
    """Resolve 其 only in an adjacent direct request to the previously questioned parties."""
    if not structure.within(term,outer) or outer["text"] not in ("要求","通知","责令"):
        return None
    lead=term["text"][:outer["start"]-term["start"]]
    if not term["text"][outer["end"]-term["start"]:].startswith("其"):
        return None
    m=re.fullmatch(r"(?:询问|约谈|告知|通知)([^，,。；;]{2,45})[，,]",lead)
    if not m:
        return None
    parent=piece(seg,term["start"]+m.start(1),term["start"]+m.end(1))
    terms,glue=split_sequence(seg,parent,r"或者|或|、|以及|和")
    if not terms or not all(PERSON.fullmatch(x["text"]) for x in terms):
        return None
    if len({x in ("或者","或") for x in glue})>1:
        return None
    return parent,terms,glue


def materials(seg,entry,focus,raw):
    if focus["text"] not in ("查阅","复制","查询","调取","核对","查验","检查","复印","提取"):
        return None
    if len(raw["materials"])!=1:
        return None
    term=entry["term"]
    doc=raw["materials"][0]
    if not doc or not term["text"].endswith(doc) or raw["recipients"] not in ([],[doc]):
        return None
    start=term["end"]-len(doc)
    if start<focus["end"] or not re.fullmatch(
            r"(?:(?:、|并|和|及|或者|或)(?:查阅|复制|查询|调取|核对|查验|检查|复印|提取))*",
            term["text"][focus["end"]-term["start"]:start-term["start"]]):
        return None
    parent=piece(seg,start,term["end"])
    terms,glue=split_sequence(seg,parent,r"以及|、|或者")
    if len(terms)>1 and re.fullmatch(r"有关(?:账簿|单据|凭证|档案|资料|文件|报告)",terms[0]["text"]):
        terms[0]=piece(seg,terms[0]["start"]+2,terms[0]["end"])
    if (not terms or not all(DOC.search(x["text"]) for x in terms)
            or len({x=="或者" for x in glue})>1 or re.search("除外|但是|移交|送达|提供给|交给|[，,]",doc)):
        return None
    return parent,terms,glue
