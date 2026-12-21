"""Lossless structural index for a target clause. No model, labels or document-specific rules."""
from collections import defaultdict
import re
import unicodedata

from caac_source_graph import digest, ensure, span

CN = "一二三四五六七八九十百千〇零两"
N = f"[{CN}]+"
NUM = r"[0-9０-９]{1,3}"
ENUM = re.compile(
    rf"(?P<cn>{N}、)|(?P<paren_cn>[（(]{N}[）)])|(?P<decimal>{NUM}(?:[.．](?![0-9０-９])|、|[）)]))"
    rf"|(?P<paren_num>[（(]{NUM}[）)])|(?P<letter>[（(][a-zA-Z][）)]|[a-zA-Z][.．)）])|(?P<circle>[①-⑳])"
)
ARTICLE = re.compile(rf"\s*第\s*[{CN}0-9０-９.．\-]+\s*条(?:之[{CN}]+)?\s*")
PAIR = {"《":"》", "〈":"〉", "“":"”", "‘":"’", "「":"」", "『":"』",
        "（":"）", "(":")", "[":"]", "【":"】", '"':'"'}
BREAK = "。！？；;：:，,、\n\r!?"
END = "。！？!?\n\r"
COLON = "：:"
HINT = re.compile("或者|或是|以及|并且|同时|而且|且|并|或|和|与|但|另行|然后|随后|再")
START = re.compile(r"(?:以下|下列|如下|各项|分别|包括|为)[^。；，：:]{0,10}$")


def ordinal(v):
    key = unicodedata.normalize("NFKC",v).strip("()、.").lower()
    if key.isdigit():
        return int(key)
    if re.fullmatch("[a-z]",key):
        return ord(key)-96
    digits = {ch:i for i,ch in enumerate("零一二三四五六七八九")}
    digits.update({"〇":0,"两":2})
    value = digit = 0
    for ch in key:
        if ch in digits:
            digit = digit*10 + digits[ch]
        elif ch in "十百千":
            value += (digit or 1)*{"十":10,"百":100,"千":1000}[ch]
            digit=0
    return value + digit


def interval(t, left, right):
    return span(t,left,right,t[left:right])


def tokens(t):
    """Scan once, keeping quoted delimiters, article references, decimals and time ratios intact."""
    stack, marks, issues = [], [], []
    head = ARTICLE.match(t)
    pos = head.end() if head else 0
    # Offsets before the first marker are retained as normal non-lexical text.
    while pos < len(t):
        ch = t[pos]
        if stack and ch == stack[-1][0]:
            stack.pop()
            pos += 1
            continue
        if not stack:
            m = ENUM.match(t,pos)
            if m:
                prefix = t[max(0,pos-25):pos].rstrip(" \t　")
                nxt = t[m.end():m.end()+8].lstrip()
                # A reference such as 第（一）、（二）项 or a parenthetical count is not a list.
                boundary = (not prefix or pos==(head.end() if head else 0) or prefix[-1] in
                            "。；;：:\n\r!?！？" or bool(START.search(prefix)))
                # A short title sometimes runs directly into the first enumerator.
                # Require a second parallel item after a separator to disambiguate references.
                if (not boundary and ordinal(m[0])==1 and m.lastgroup.startswith("paren") and
                        not prefix.endswith(("第","、")) and
                        re.search(r"(?:^|[。！？\n])[^，,。；;：:]{1,30}$",t[max(0,pos-32):pos])):
                    nxt_mark = re.search(r"[；;。]\s*([（(](?:二|2|２)[）)])",t[m.end():m.end()+600])
                    boundary=bool(nxt_mark and ENUM.fullmatch(nxt_mark[1]).lastgroup==m.lastgroup)
                if boundary and not re.match(r"^(?:项|款|条)(?:规定|所|的|、|[（(]|$)",nxt):
                    marks.append((pos,m.end(),"index",m.lastgroup,ordinal(m[0])))
                    pos=m.end()
                    continue
            if ch in BREAK:
                left,right=t[pos-1:pos], t[pos+1:pos+2]
                if not (ch in "，,：:" and left.isdigit() and right.isdigit()):
                    marks.append((pos,pos+1,"cut",ch,0))
        if ch in PAIR:
            stack.append((PAIR[ch],pos))
        elif ch in PAIR.values():
            issues.append(["unmatched_close",pos])
        pos+=1
    issues.extend(["unmatched_open",p] for _,p in stack)
    return marks, issues


def chunks(t, marks):
    """Each character belongs to exactly one leaf, including labels and punctuation."""
    out,begin,marker=[],0,None
    head=ARTICLE.match(t)
    def flush(stop, sep):
        nonlocal marker,begin
        if stop<=begin:
            return
        content=t[begin:stop]
        if not content.strip(BREAK+" \t　") or (head and begin==0 and stop<=head.end()):
            if out and not marker:
                out[-1]["stop"]=stop
                begin=stop
            return
        out.append(dict(start=begin,stop=stop,marker=marker,sep=sep))
        marker,begin=None,stop
    for a,b,kind,val,num in marks:
        if kind=="index":
            flush(a,"")
            marker=(a,b,val,num)
        else:
            flush(b,val)
    flush(len(t),"")
    if not out:
        out.append(dict(start=0,stop=len(t),marker=marker,sep=""))
    out[-1]["stop"]=len(t)
    return out


def build(t):
    """Article → paragraphs → nested lists/items → clauses → punctuation-delimited fragments."""
    ensure(isinstance(t,str) and bool(t.strip()) and len(t)<=100000,"Missing or oversized target")
    marks,issues=tokens(t)
    rows=chunks(t,marks)
    nodes,leaves=[],[]
    def node(kind,parent,at,**more):
        nid=len(nodes)
        nodes.append(dict(id=nid,kind=kind,parent=parent,start=at,stop=at,children=[],**more))
        if parent is not None:
            nodes[parent]["children"].append(nid)
        return nid
    root=node("article",None,0)
    subsequent=defaultdict(list)
    for j,x in enumerate(rows):
        if x["marker"]:
            _,_,style,n=x["marker"]
            subsequent[style].append((j,n))
    # Only look as far as the next marker of the same form, never join restarted lists.
    future={}
    for group in subsequent.values():
        for (j,_),pair in zip(group,group[1:]):
            future[j]=pair
    stack=[]
    para=clause=None
    previous=""
    for j,x in enumerate(rows):
        start,stop=x["start"],x["stop"]
        marker=x["marker"]
        if previous and previous in END and stack:
            keep=0
            for depth,state in enumerate(stack,1):
                nxt=future.get(state["row"])
                if nxt and nxt[1]==state["n"]+1 and nxt[0]-j<=24:
                    keep=depth
            if not keep and not marker:
                issues.append(["check_list_tail",start])
            stack=stack[:keep]
        if para is None or (not stack and previous and previous in END):
            para=node("paragraph",root,start)
            clause=None
        if marker:
            a,b,style,n=marker
            level=next((i for i in range(len(stack)-1,-1,-1) if stack[i]["style"]==style),None)
            if level is not None and not (n==1 and previous and previous in COLON):
                stack=stack[:level+1]
                active=stack[-1]
                if n!=active["n"]+1:
                    issues.append(["index_gap",a])
            else:
                if len(stack)>=12:
                    issues.append(["excessive_depth",a])
                    stack=[]
                parent=stack[-1]["item"] if stack else para
                intro=clause if clause is not None and nodes[clause]["parent"]==parent else None
                lst=node("list",parent,start,style=style,intro=intro)
                active=dict(style=style,lst=lst)
                stack.append(active)
                if n!=1:
                    issues.append(["index_not_first",a])
            active.update(item=node("item",active["lst"],start,number=n,marker=interval(t,a,b)),n=n,row=j)
            clause=None
        parent=stack[-1]["item"] if stack else para
        if (clause is None or nodes[clause]["parent"]!=parent or
                (previous and previous in "。；;！？!?\n\r：:")):
            clause=node("clause",parent,start)
        i=len(leaves)+1
        leaf=node("fragment",clause,start,index=i)
        nodes[leaf]["stop"]=stop
        part=interval(t,start,stop)
        joins=[interval(t,m.start(),m.end()) for m in HINT.finditer(t,start,stop)]
        leaves.append(dict(i=i,node=leaf,span=part,separator=x["sep"],
                           items=[state["item"] for state in stack],connectors=joins))
        previous=x["sep"]
    for n in reversed(nodes):
        if n["children"]:
            n["stop"]=nodes[n["children"][-1]]["stop"]
    tree=dict(sha=digest(t),size=len(t),nodes=nodes,leaves=leaves,issues=issues)
    verify(t,tree)
    return tree


def verify(t,tree):
    """Prove parent/child containment and an exhaustive, ordered, non-overlapping cover."""
    ns,ls=tree["nodes"],tree["leaves"]
    ensure(tree["sha"]==digest(t) and tree["size"]==len(t) and ns and ls and
           ns[0]["kind"]=="article" and ns[0]["parent"] is None and
           (ns[0]["start"],ns[0]["stop"])==(0,len(t)), "Wrong tree root")
    visited={0}
    for i,n in enumerate(ns):
        ensure(n["id"]==i and i in visited and n["start"]<n["stop"],"Bad node")
        cursor=n["start"]
        for k in n["children"]:
            ensure(type(k) is int and i<k<len(ns) and k not in visited,"Bad child link")
            q=ns[k]
            ensure(q["parent"]==i and cursor==q["start"],"Tree gap or overlap")
            cursor=q["stop"]
            visited.add(k)
        if n["kind"]!="fragment":
            ensure(cursor==n["stop"],"Incomplete parent")
        else:
            ensure(not n["children"],"Fragment with children")
    ensure(len(ls)==sum(n["kind"]=="fragment" for n in ns),"Leaf cardinality")
    cursor=0
    for j,x in enumerate(ls,1):
        a,b,z=span(t,*x["span"])
        n=ns[x["node"]]
        ensure(n["kind"]=="fragment" and x["i"]==j==n["index"] and a==cursor
               and (n["start"],n["stop"])==(a,b),"Leaf mismatch")
        cursor=b
    ensure(cursor==len(t),"Lost text")


def neutral(tree):
    """Supply only neutral structural hints, not the gold or another model's opinions."""
    ns=tree["nodes"]
    return [[x["i"],[ns[y]["number"] for y in x["items"]],x["span"][2]] for x in tree["leaves"]]
