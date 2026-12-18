"""Extended measure frames. Keep the first parser replayable with its original code fingerprint."""
from __future__ import annotations

import re
from decimal import Decimal

import caac_rule_quantity as base
from caac_rule_logic import cut,ident
from caac_source_graph import ensure, Invalid

N,D=base.N,base.DURATION
VERB=r"(?:上调|下调|调整|增加|减少|涨价|降价|执行|申请|续期|变更|延期|申请延期|起降|往返|飞行|起飞|降落|值勤|值班|参加|接受|组织|进行|开展|提交|报送|发布|检查|评估|复核|审核|办理|安排)"
LIMIT=r"(?:不得超过|最多|至多|不超过|至少|不得少于|不少于)"
RATE=re.compile(rf"每(?P<period>{N})?(?P<per>{D})"
                rf"(?P<pre>{LIMIT})?(?P<verb>{VERB})?(?P<post>{LIMIT})?(?P<value>{N})\s*(?P<unit>次|班|架次)")
# Absolute position in a named month is not an elapsed time from a triggering event.
CALENDAR=re.compile(rf"(?P<anchor>每年(?P<m1>{N})月(?:(?:和|及|与|、)(?P<next>次年)?(?P<m2>{N})月)?)"
                    rf"(?:的)?(?P<op>第)(?P<value>{N})(?P<unit>个?工作日|日历日|日)")
LOOKBACK=re.compile(rf"(?P<op>前|过去|近)(?P<value>{N})\s*(?P<unit>个?月|年|日|天|个?工作日)"
                    r"(?=(?:内|的)?(?:收入|费用|价格|成本|财务|工资|统计|数据|记录|报告|经营|考核|飞行|运行|业绩|经历|情形|情况))")
PERSON=re.compile(rf"(?P<op>{base.BEFORE})?(?P<verb>(?:应当|应|须|必须)?(?:包括|配备|安排|指定|设置|由|有|包含))?"
                  rf"(?P<value>{N})\s*(?P<unit>名|人)(?P<suffix>及以上|及以下|以上|以下)?")
SPECIAL=r"(?:个?飞行小时|个?飞行循环|个?循环|班次|班|架次|个?起落|个?航段|人次|个?飞行日|飞行分钟)"
TECH=re.compile(rf"(?P<op>{base.BEFORE})\s*(?P<value>{N})[ \t]*(?P<unit>{SPECIAL})"
                rf"(?:(?P<or>或者|或)(?P<value2>{N})[ \t]*(?P<unit2>{SPECIAL}))?")
AFTER=re.compile(rf"(?P<value>{N})[ \t]*(?P<unit>{SPECIAL})(?P<op>及以上|及以下|以上|以下|以内)")
WARN=re.compile(rf"(?:至少|最多|不低于|不少于|大于|不得超过|不超过|以下|低于|不得少于|原则上每)"
                rf"[^，。；;：:\n]{{0,10}}?{N}\s*(?:{SPECIAL}|名|个?工作日|次|个?学时)|"
                rf"每年[^，。；;\n]{{1,25}}?第{N}个?工作日")
UNITS={"名":"人","班次":"班"}
COUNTS={"飞行循环","循环","班","架次","起落","航段","人次","人","次"}


def numerical(text,m,kind):
    out=dict(kind=kind,span=cut(text,*m.span()),anchor=None,period=None,limits=[],issues=[])
    def piece(name):
        return cut(text,*m.span(name)) if m[name] else None
    def add(op,cue):
        v,u=base.amount(m["value"],m["unit"])
        u=UNITS.get(u,u.removeprefix("个"))
        ensure(u not in COUNTS or Decimal(v)==int(Decimal(v)),"fractional_count")
        out["limits"].append(dict(op=op,value=v,unit=u,number=piece("value"),unit_span=piece("unit"),cue=cue))
    if kind=="frequency":
        ensure(not (m["pre"] and m["post"]), "double_frequency")
        d=base.number(m["period"] or "一")
        ensure(d>0 and d==int(d), "invalid_period")
        out["period"]=dict(value=base.decimal_string(d),unit=base.CANON.get(m["per"],m["per"]),
                           span=cut(text,m.start(),m.end("per")))
        out["predicate"]=piece("verb")
        cue=piece("pre") or piece("post")
        add(base.OPS[cue[2]] if cue else "stated_count",cue)
        out["issues"].append("period_basis_required")
    elif kind=="calendar":
        out["anchor"]=piece("anchor")
        out["months"]=[]
        for name in ("m1","m2"):
            if m[name]:
                month=base.number(m[name])
                ensure(month==int(month) and 1<=month<=12,"invalid_month")
                out["months"].append(dict(month=int(month),year_offset=int(bool(name=="m2" and m["next"])),
                                          proof=piece(name)))
        idx=base.number(m["value"])
        max_day=min(29 if x["month"]==2 else 30 if x["month"] in (4,6,9,11) else 31 for x in out["months"])
        ensure(1<=idx<=max_day and idx==int(idx),"invalid_ordinal")
        add("ordinal",piece("op"))
        out["issues"].extend(["calendar_basis_required","schedule_review"])
    elif kind=="coverage":
        add("lookback",piece("op"))
        out["issues"].append("coverage_not_deadline")
    elif kind=="headcount":
        op1=base.OPS.get(m["op"])
        op2=base.OPS.get((m["suffix"] or "").removeprefix("及"))
        ensure((op1 or op2) and (not op1 or not op2 or op1==op2),"inconsistent_count")
        add(op1 or op2,piece("op") or piece("suffix"))
        out.update(kind="comparison",predicate=piece("verb"),second_cue=piece("suffix"))
        out["issues"].append("participant_scope_review")
    elif kind=="aviation_suffix":
        add(base.OPS[m["op"].removeprefix("及")],piece("op"))
        out.update(kind="comparison")
        out["issues"].append("endpoint_basis_review")
    elif kind=="aviation":
        add(base.OPS[m["op"]],piece("op"))
        out.update(kind="comparison")
        if m["or"]:
            out["span"]=cut(text,m.start(),m.start("or"))
            out["issues"].append("alternative_measure_review")
            out["connector"]=piece("or")
            v,u=base.amount(m["value2"],m["unit2"])
            u=UNITS.get(u,u.removeprefix("个"))
            ensure(u not in COUNTS or Decimal(v)==int(Decimal(v)),"fractional_count")
            second=dict(kind="alternative",span=cut(text,m.start("value2"),m.end()),period=None,
                        anchor=None,connector=piece("or"),issues=["alternative_measure_review","missing_shared_operator"],
                        limits=[dict(op="stated_value",value=v,unit=u,number=piece("value2"),
                                     unit_span=piece("unit2"),cue=None)])
            return [out,second]
    return [out]


def new_frames(text):
    """Only replace full spans. Never keep a numeric suffix after a rejected longer reading."""
    frames=[]
    for kind,rule in (("calendar",CALENDAR),("frequency",RATE),("aviation",TECH),("aviation_suffix",AFTER),
                      ("headcount",PERSON),("coverage",LOOKBACK)):
        for m in rule.finditer(text):
            i,j=m.span()
            if kind=="headcount" and (not m["op"] and not m["suffix"] or
                                      m["unit"]=="人" and not m["verb"] and not (m["suffix"] or "").startswith("及")):
                continue
            if kind=="coverage" and not re.search(r"(?:^|[，。；：,;]|\s|根据|参照|最近|过去|截至|此前|提交|查验|提供|保留|查阅|连续|审查|统计|列明|审核)$",text[:i]):
                continue
            if any(x[0]<j and i<x[1] for x in frames):
                continue
            # Do not consume an external "至少" belonging to the original full-rate frame.
            if kind=="frequency" and (text[:i].endswith("至少") or not(m["pre"] or m["post"]) and m["unit"]=="次"):
                continue
            try:
                ensure(not base.UNSUPPORTED_LEFT.search(text[max(0,i-14):i]),"unsafe_left")
                ensure(not re.search(r"(?:小于|低于|超过|少于|大于|高于)\s*(?:或是|或|或者)\s*$",
                                     text[max(0,i-16):i]),"unsafe_operator")
                if kind in ("aviation_suffix","headcount") and (kind=="aviation_suffix" or not m["op"]):
                    ensure(not re.search(rf"(?:{base.BEFORE})\s*$",text[max(0,i-14):i]),"partial_op")
                ensure(not base.UNSUPPORTED_RIGHT.match(text[j:j+20]),"unsafe_right")
                ensure(not re.search(r"[0-9０-９][,，]\s*$",text[max(0,i-5):i]),"grouped_number")
                records=numerical(text,m,kind)
                if re.search(r"(?:通常|一般|原则上)[^，,；。;\n]{0,12}$",text[max(0,i-20):i]):
                    for x in records:
                        x["issues"].append("qualified_default")
                frames.append((i,j,records,None))
            except Invalid as exc:
                frames.append((i,j,[],dict(span=cut(text,i,j),reason=str(exc))))
    return frames


def replace(text,items,held):
    """A single frame may replace a period and count. Partial overlaps are quarantined."""
    def spans(y):
        a,b,_=y["span"]
        return a,b
    edited=[]
    for i,j,records,problem in new_frames(text):
        def hits(x):
            a,b=spans(x)
            return a<j and i<b
        clash=[x for x in items+held if hits(x)]
        if any(not (i<=spans(x)[0] and spans(x)[1]<=j) for x in clash):
            # A prefix comparator such as 不少于... cannot be dropped by parsing a suffix.
            if not problem and any(spans(x)[0]<i and spans(x)[1]>=j and x.get("limits") for x in clash):
                continue
            problem=dict(span=cut(text,min([i]+[spans(x)[0] for x in clash]),
                                    max([j]+[spans(x)[1] for x in clash])),reason="ambiguous_overlap")
        items=[x for x in items if not hits(x)]
        held=[x for x in held if not hits(x)]
        if problem:
            held.append(problem)
        else:
            edited.extend(records)
    for match in WARN.finditer(text):
        if not any(x["span"][0]<match.end() and match.start()<x["span"][1] for x in items+held+edited):
            held.append(dict(span=cut(text,*match.span()),reason="unsupported_frame"))
    return items,held,edited


def discover(text):
    items,held,new=replace(text,*base.discover(text))
    return sorted(items+new,key=lambda q:q["span"]),sorted(held,key=lambda q:q["span"])


def observe(source,text,cards,groups):
    """Use the same recognition in graph construction. New frame types require scope review."""
    linked,held=base.observe(source,text,cards,groups)
    items,held,new=replace(text,list(linked.values()),held)
    for q in new:
        owners,reason=base.binding(text,q,cards)
        if reason in ("owner_missing","ambiguous_owner"):
            held.append(dict(span=q["span"],reason=reason,candidates=[c["id"] for c in owners],observation=q))
            continue
        owner,=owners
        q["issues"].append("extended_scope_review")
        q.update(owner=owner["id"],binding=reason,code=base.direct_code(q,owner["event"]["focus"]),
                 target=base.measure_target(source,text,q,owner,reason))
        q["id"]=ident("quantity",source,q)
        items.append(q)
    return {v["id"]:v for v in sorted(items,key=lambda x:x["span"])},sorted(held,key=lambda q:q["span"])
