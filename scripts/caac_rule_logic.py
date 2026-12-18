"""Evidence-addressed, three-valued rule expressions. No document IDs or answers are rules."""
from __future__ import annotations

import re

import caac_source_graph as sg
from caac_source_graph import ensure

# Different roles at the same position must never share case facts.
AXES = {"conditions", "actions", "objects", "actors", "materials", "recipients", "exceptions", "contents"}
LINK = {"或者":"any", "或":"any", "或是":"any", "并且":"all", "且":"all", "以及":"all"}
BRACKET = {"(":")", "（":"）"}
ANY = re.compile(r"(?:下列|以下|如下)(?:情形|情况|条件|行为)(?:之一|中的任一项)")
ALL = re.compile(r"同时(?:具备|满足|符合)(?:下列|以下|如下)(?:全部)?条件")
CONTENTS = re.compile(r"至少(?:应当)?(?:明确|载明|包括|包含|规定)(?:下列|以下|如下)内容")
MODALS = re.compile(r"不得|严禁|不准|禁止|必须|应当|可以|方可|不应当|不应")
STOP = re.compile(r"[。！？；;：:\n]|(?<!\d)\.(?!\d)")


def ident(kind, *values):
    return kind + "-" + sg.digest(sg.pack(values))[:32]


def cut(text, i, j):
    return sg.span(text, i, j, text[i:j])


def atom(source, axis, piece):
    ensure(axis in AXES, "unknown_axis")
    return dict(op="atom", axis=axis, span=piece, key=ident("fact",source,axis,piece))


def join(op, args, cues):
    ensure(op in ("any","all","not","except"), "unknown_logic")
    ensure(isinstance(args,list) and (len(args)==1 if op=="not" else len(args)==2 if op=="except"
                                      else 2<=len(args)<=100), "operator_arity")
    ensure(type(cues) is list and cues, "missing_connector")
    return dict(op=op, args=args, cues=cues)


def leaves(expr):
    if expr["op"] == "atom":
        yield expr
    else:
        for sub in expr["args"]:
            yield from leaves(sub)


def verify(expr, source, text, depth=0):
    ensure(depth<=12, "excessive_nesting")
    if expr["op"]=="atom":
        ensure(expr==atom(source,expr["axis"],sg.span(text,*expr["span"])), "atom_mismatch")
        return
    ensure(expr==join(expr["op"],expr["args"],[sg.span(text,*s) for s in expr["cues"]]), "tree_mismatch")
    for a in expr["args"]:
        verify(a,source,text,depth+1)
    keys = [x["key"] for x in leaves(expr)]
    ensure(len(keys)==len(set(keys)), "duplicate_member")


def truth(expr, facts):
    """None is unknown, including an absent fact. A false result never implies permission."""
    keys = {x["key"] for x in leaves(expr)}
    ensure(type(facts) is dict and set(facts)<=keys and all(v is None or type(v) is bool for v in facts.values()),
           "invalid_case_facts")
    def visit(e):
        op=e["op"]
        if op=="atom":
            return facts.get(e["key"])
        join(op,e["args"],e["cues"])
        values=[visit(a) for a in e["args"]]
        if op=="not":
            return None if values[0] is None else not values[0]
        if op=="except":
            values[1]=None if values[1] is None else not values[1]
        if op=="any":
            return True if True in values else None if None in values else False
        return False if False in values else None if None in values else True
    return visit(expr)


def formula(source, text, axis, parts):
    """Parse only explicitly separated, already delimited operands. No implicit AND precedence."""
    parts=sorted(parts)
    ensure(2<=len(parts)<=100, "operand_count")
    for p in parts:
        sg.span(text,*p)
    ensure(len({p[2] for p in parts})==len(parts), "repeated_operand")
    # Parentheses must wrap complete operands. Do not climb across a sentence or a missing member.
    start,end=parts[0][0],parts[-1][1]
    while start and text[start-1] in BRACKET:
        start-=1
    while end<len(text) and text[end] in BRACKET.values():
        end+=1
    tokens=[]
    for p in [*parts,None]:
        stop=p[0] if p else end
        ensure(start<=stop, "overlap")
        while start<stop:
            m=re.match(r"[\t ]+|或者|或是|或|并且|以及|且|[（）()]",text[start:stop])
            ensure(m, "unresolved_link")
            if not m[0].isspace():
                tokens.append(cut(text,start,start+m.end()))
            start+=m.end()
        if p:
            tokens.append(atom(source,axis,p))
            start=p[1]
    index=0
    def group(close=None,depth=0):
        nonlocal index
        ensure(depth<12, "excessive_nesting")
        args,links=[],[]
        while index<len(tokens):
            x=tokens[index]
            if type(x) is list and x[2] in BRACKET.values():
                ensure(x[2]==close,"mismatched_close")
                index+=1
                break
            index+=1
            if len(args)==len(links):
                if isinstance(x,dict):
                    args.append(x)
                else:
                    ensure(x[2] in BRACKET,"missing_operand")
                    args.append(group(BRACKET[x[2]],depth+1))
            else:
                ensure(type(x) is list and x[2] in LINK,"missing_operator")
                links.append(x)
        else:
            ensure(close is None, "missing_close")
        ensure(len(args)==len(links)+1,"missing_operand")
        if not links:
            return args[0]
        ops={LINK[x[2]] for x in links}
        ensure(len(ops)==1,"mixed_precedence")
        return join(next(iter(ops)),args,links)
    result=group()
    ensure(index==len(tokens), "trailing_expression")
    verify(result,source,text)
    return result


def sentence(text, span, *, comma=False):
    sep=re.compile(STOP.pattern+r"|[，,]") if comma else STOP
    i,j=span[:2]
    left=max((s.end() for s in sep.finditer(text,0,i)),default=0)
    stop=sep.search(text,j)
    return left,stop.start() if stop else len(text)


def group_record(source,text,axis,expr,owners,origin,**extra):
    verify(expr,source,text)
    ensure(axis in AXES and owners and len(set(owners))==len(owners), "missing_owner")
    ensure(all(x["axis"]==axis for x in leaves(expr)), "cross_axis_group")
    payload=dict(axis=axis,expr=expr,owners=owners,origin=origin,**extra)
    return dict(id=ident("logic",source,payload),**payload)


def action_groups(source,text,cards,issues):
    """Build a group once. Sharing an overt subject and modal is necessary, not sufficient."""
    run=[]
    def finish(items):
        if len(items)<2:
            return
        owners=[c["id"] for c in items]
        es=[c["event"] for c in items]
        first=es[0]
        terms=[e["focus"] for e in es]
        signatures=[sg.pack([e[k] for k in ("kind","modal","actors","conditions","exceptions","times")])
                    for e in es]
        a,b=sentence(text,terms[0],comma=True)
        try:
            ensure(first["kind"]=="要求" and first["modality"] and first["actors"]
                   and len(set(signatures))==1,"different_owners")
            ensure(not re.search(r"(?:或|或是|或者|并且|且|以及|、|和|及|与)$",text[a:terms[0][0]])
                   and not re.match(r"(?:或|并且|且|以及|、|和|及|与)",text[terms[-1][1]:b]),
                   "truncated_action_group")
            expr=formula(source,text,"actions",terms)
            yield group_record(source,text,"actions",expr,owners,"adjacent_heads",
                               modality=first["modality"], shared_modal=first["modal"])
        except sg.Invalid:
            for k in owners:
                issues[k].add("action_scope_unclear")
    for card in sorted(cards,key=lambda c:c["event"]["focus"]):
        if run:
            left=run[-1]["event"]["focus"][1]
            right=card["event"]["focus"][0]
            link=text[left:right].strip()
            if not re.fullmatch(r"(?:[()（） ]*(?:或者|或是|或|并且|且|以及)[()（） ]*)",link):
                yield from finish(run)
                run=[]
        run.append(card)
    yield from finish(run)


def local_exceptions(source,text,card):
    """A postpositive parenthesis belongs only to the immediately preceding named recipient."""
    e=card["event"]
    result=[]
    for ex in e["exceptions"]:
        a,b,word=sg.span(text,*ex)
        if not word.endswith("除外") or not a or b>=len(text) or text[a-1] not in BRACKET \
                or text[b]!=BRACKET[text[a-1]]:
            continue
        rec=[p for p in e["recipients"] if p[1]==a-1 and p[0]>=e["focus"][1]]
        if len(rec)!=1 or re.search(r"[及与和、或（）()]|以及",rec[0][2]):
            continue
        # A trailing parenthesis after an entire coordinated list is not locally decidable.
        following=[p for p in e["recipients"] if p[0]>b]
        if not following or not re.fullmatch("和|及|以及|与|、",text[b+1:min(p[0] for p in following)]):
            continue
        if len(e["recipients"])!=2 or rec[0]!=min(e["recipients"]):
            continue
        inner=cut(text,a,b-2)
        candidate=dict(owner=card["id"],axis="recipients",target=atom(source,"recipients",rec[0]),
                       exception=atom(source,"exceptions",inner),scope=cut(text,a-1,b+1),
                       cue=cut(text,b-2,b),peer=atom(source,"recipients",following[0]))
        result.append(dict(id=ident("except",source,candidate),**candidate))
    return result


def target_applicability(local, recipient_key, trigger, facts):
    """Report only applicability to this recipient. Never infer anything about other acts."""
    ensure(type(trigger) is bool or trigger is None,"invalid_trigger")
    applies=truth(local["exception"],facts)
    ensure(recipient_key in (local["target"]["key"],local["peer"]["key"]), "foreign_recipient")
    if recipient_key!=local["target"]["key"]:
        return trigger
    if applies is True or trigger is False:
        return False
    return None if trigger is None or applies is None else True


def group_candidates(source,text,card,lists,issues):
    """Recover complete enumerations only when numbering, scope and the introductory cue agree."""
    e,k=card["event"],card["id"]
    i,j,verb=e["focus"]
    if e["logic"] in ("any","all"):
        if not any(v["kind"]=="list" and v["op"]==e["logic"] and v["members"]==e["conditions"]
                   and v["span"]==e["cue"] for v in signals(text,lists)):
            issues.add("condition_scope_unclear")
            return
        ensure(len(e["conditions"])>=2 and e["cue"] and
               (ANY if e["logic"]=="any" else ALL).fullmatch(e["cue"][2]) and
               any(not g["issues"] and g["members"]==e["conditions"] and g["logic_hint"]==e["logic"]
                   for g in lists), "unlicensed_condition_set")
        expr=join(e["logic"],[atom(source,"conditions",p) for p in e["conditions"]],[e["cue"]])
        yield group_record(source,text,"conditions",expr,[k],"indexed_conditions")
    elif len(e["conditions"])>1:
        try:
            expr=formula(source,text,"conditions",e["conditions"])
            yield group_record(source,text,"conditions",expr,[k],"inline_conditions")
        except sg.Invalid:
            issues.add("condition_scope_unclear")
    # Missing upstream fields remain unconfirmed. A recognition is not a repair of other roles.
    if len(lists)!=1:
        return
    g=lists[0]
    members=g["members"]
    if not members or j>members[0][0] or g["issues"]:
        return
    a,b=sentence(text,e["focus"])
    if b>=len(text) or text[b] not in "：:" or not re.fullmatch(
            r"\s*[（(][一1１aA][)）]\s*",text[b+1:members[0][0]]):
        return
    head=text[a:b]
    if not numbered_boundaries(text,members):
        issues.add("list_incomplete")
        return
    if not e["conditions"] and e["logic"]=="unknown":
        cues=[(op,m) for op,rx in (("any",ANY),("all",ALL)) for m in rx.finditer(head)]
        if len(cues)==1:
            op,m=cues[0]
            if g["logic_hint"]==op and a+m.end()<=i and not re.search(r"(不|非|没有|无|除)$",head[:m.start()]) \
                    and len(list(MODALS.finditer(text,a+m.end(),i)))==1:
                expr=join(op,[atom(source,"conditions",p) for p in members],[cut(text,a+m.start(),a+m.end())])
                issues.add("recovered_group_unconfirmed")
                yield group_record(source,text,"conditions",expr,[k],"recovered_list")
    m=CONTENTS.search(head)
    if m and a+m.start()<=i<j<=a+m.end() and e["modality"]=="must" and len(members)>=2:
        expr=join("all",[atom(source,"contents",p) for p in members],[cut(text,a+m.start(),a+m.end())])
        issues.add("minimum_list_review")
        yield group_record(source,text,"contents",expr,[k],"minimum_list",exhaustive=False)


def alternatives(source,text,card,issues):
    e,k=card["event"],card["id"]
    i,j,word=e["focus"]
    # Only split a delimited phrase. A clause-wide regular expression would eat the next predicate.
    pool=[(axis,p) for axis in ("actors","recipients","materials") for p in e[axis]]
    for s in card["qualifiers"]:
        if s and text.startswith(s,j) and word in {"有","设有","配备","设置","提供","提交","持有","取得","具有","具备"}:
            pool.append(("objects",cut(text,j,j+len(s))))
    for axis,p in pool:
        a,b,label=sg.span(text,*p)
        links=list(re.finditer(r"或者|或是|或",label))
        if not links:
            continue
        if re.search(r"[，,。；;、和与及（）()且]|不论|无论|无须|除外|其他|可能|或许|分别|如需要",label) or MODALS.search(label) \
                or re.search(r"(?:或|或者|、|及|和|与)$",text[:a]) or re.match(r"或|、|及|和|与|[（(]",text[b:]):
            issues.add("coordinated_phrase_unclear")
            continue
        bounds=[(a,*(a+m.end() for m in links)),(*(a+m.start() for m in links),b)]
        if any(not 1<=v-u<=40 for u,v in zip(*bounds)):
            issues.add("coordinated_phrase_unclear")
            continue
        terms=[cut(text,u,v) for u,v in zip(*bounds)]
        try:
            expr=formula(source,text,axis,terms)
            yield group_record(source,text,axis,expr,[k],"delimited_nouns")
        except sg.Invalid:
            issues.add("coordinated_phrase_unclear")


def global_exception(source,text,card,cards):
    """Allow only an introductory or trailing explicit exception attached to one complete rule."""
    e=card["event"]
    if len(e["exceptions"])!=1 or not e["modal"]:
        return None
    a,b=sentence(text,e["focus"])
    if len([x for x in cards if a<=x["event"]["focus"][0]<b])!=1:
        return None
    i,j,w=sg.span(text,*e["exceptions"][0])
    if not (a<=i<j<=b) or re.search("[、，,。；;（）()或且]|但是|另有规定",w):
        return None
    if i==a and w.startswith("除") and w.endswith("外") and text[j:j+1] in ("，",",") and j<=e["modal"][0]:
        lo,hi=i+1,j-1
    elif j==b and w.endswith("除外") and i>e["focus"][1] and re.search(r"[，,]但(?:是)?$",text[a:i]):
        lo,hi=i,j-2
    else:
        return None
    if hi<=lo:
        return None
    item=dict(owner=card["id"],axis="rule",exception=atom(source,"exceptions",cut(text,lo,hi)),
              scope=cut(text,i,j),cue=cut(text,hi,j))
    return dict(id=ident("except",source,item),**item)


def recognize(source,text,cards,lists):
    """Return operator trees, scoped exceptions and abstentions for one version of one clause."""
    groups,locals_={},{}
    issues={c["id"]:set() for c in cards}
    def put(batch):
        for g in batch:
            groups[g["id"]]=g
    put(action_groups(source,text,cards,issues))
    for c in cards:
        k=c["id"]
        put(group_candidates(source,text,c,lists,issues[k]))
        put(alternatives(source,text,c,issues[k]))
        scoped=local_exceptions(source,text,c)
        if not scoped:
            whole=global_exception(source,text,c,cards)
            if whole:
                scoped=[whole]
        if len(c["event"]["exceptions"])!=len(scoped):
            issues[k].add("exception_scope_unclear")
        for entry in scoped:
            locals_[entry["id"]]=entry
    return groups,locals_,issues


def numbered_boundaries(text,members):
    if not 2<=len(members)<=100 or len({m[2] for m in members})!=len(members):
        return False
    for x,y in zip(members,members[1:]):
        if not re.fullmatch(r"[。；;.]\s*[（(][一二三四五六七八九十百零〇0-9０-９A-Za-z]{1,6}[)）]\s*",text[x[1]:y[0]]):
            return False
    # A missing terminator, an unnumbered trailing sentence or an ambiguous nested sequence is held.
    return bool(re.match(r"\s*(?:[。.]|[；;]\s*$)",text[members[-1][1]:])) and not any(
        re.search(r"[。]|(?<!\d)\.(?!\d)",p[2]) for p in members)


def signals(text,lists):
    """Index raw connectives even when all actions or formatted qualifiers were missed."""
    result=[]
    for m in re.finditer(r"或者|或是|或(?!许|然)|并且|且|除外|除非|另有规定|方可|(?:任意|任)一项|"
                         r"同时具备|同时满足|同时符合|(?:以下|下列|如下)(?:条件|情况|行为|情形)之一",text):
        w=m[0]
        if w in LINK:
            kind=LINK[w]
        elif w in ("除外","除非","另有规定"):
            kind="exception"
        elif w=="方可":
            kind="necessary"
        else:
            kind="heading"
        result.append(dict(kind=kind,span=cut(text,*m.span())))
    for row in lists:
        if row["issues"] or row["logic_hint"]=="unknown":
            continue
        members=row["members"]
        if not numbered_boundaries(text,members):
            continue
        # A number series alone never establishes what role it plays.
        before=text[:members[0][0]]
        colon=re.search(r"[：:]\s*[（(][一1１aA][)）]\s*$",before)
        if not colon:
            continue
        start=max((x.end() for x in STOP.finditer(text,0,colon.start())),default=0)
        cues=[(op,m) for op,rx in (("any",ANY),("all",ALL)) for m in rx.finditer(text,start,colon.start())]
        if len(cues)!=1:
            continue
        op,m=cues[0]
        if op!=row["logic_hint"] or re.search(r"(?:不|非|没有|无|除|未|不得)$",text[start:m.start()]):
            continue
        result.append(dict(kind="list",span=cut(text,*m.span()),op=op,members=members))
    return result
