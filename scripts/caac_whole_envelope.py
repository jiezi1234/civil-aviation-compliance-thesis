"""Classifications, scope statements and examples are separate from operative actions."""
from copy import deepcopy
import re

import caac_whole_occurrences as occ
import caac_whole_decode as dec
import caac_whole_structure as st
import caac_whole_roles as roles
from caac_whole_tasks import sg, ctx, ensure
from caac_whole_roles import change, cut, note, unique

HEAD = re.compile(r"(?:存在|出现|具有|发生|有)(?:下列|以下|如下)(?:情形|情况|行为|问题)(之一)?"
                  r"(?:的|时)?[，,]\s*(?:依法|应当|应|可|可以|必须)?(判定|认定|确定|视)(?:为|属于)")
CHILD = re.compile(r"(?:^|\n)\s*([1-9]\d?)[.．、]\s*(?!\d)")
EXAMPLE = re.compile(r"[，,]\s*((?:主要)?包括(?:但不限于)?)[：:]")
MARKED = re.compile(r"(?:^|\n)\s*(?:[（(][0-9０-９一二三四五六七八九十]+[)）]|[A-Z][.．])\s*")
OVERRIDE = re.compile(r"必须|应当|不得|严禁|不准|可以|负责")
DOC = re.compile(r"证|表|合同|记录本|记录|通知书|证书|执照|文件|材料|单据|手册|证明|复印件|报告")
ENTITY = re.compile(r"(?:组织|局|部门|企业|公司|持有人|人员|个人|申请人|管理者|机构|单位|营运人|运行人|运营人|承运人|机场|负责人|用户|驾驶员|检查员)$")
LINK = re.compile(r"以及|或者|和|与|、|或|及")
CROSS = re.compile(r"(?:第[一二三四五六七八九十百千0-9０-９.．]+\s*条|附件[一二三四五六七八九十0-9０-９]+)")


def nested(t, c, card):
    h = card["event"]["focus"]
    header = next((m for m in HEAD.finditer(t) if m.start(2)==h[0] and m.end(2)==h[1]),None)
    if not header:
        return None
    groups = [g for g in c["groups"] if 0 <= g["members"][0][0]-header.end() < 50
              and not set(g["issues"])-{"multiple_sentences"}]
    if len(groups)!=1:
        return None
    children = []
    for member in groups[0]["members"]:
        edge = EXAMPLE.search(t,member[0],member[1])
        if not edge:
            children.append(dict(label=member, scope=member, intro=None, examples=[], exhaustive=None))
            continue
        entries, examples = list(CHILD.finditer(t,edge.end(),member[1])), []
        if not entries or [int(m[1]) for m in entries] != list(range(1,len(entries)+1)):
            return None
        for i,m in enumerate(entries):
            start, end = m.end(), entries[i+1].start() if i+1<len(entries) else member[1]
            end = start + len(t[start:end].rstrip("，。；,; \r\n"))
            if start>=end:
                return None
            x = cut(t,start,end)
            boundaries = [ctx.span(t,z) for z in re.finditer(
                r"(?:高于|大于|超过|低于|少于)\s*\d+(?:[.．]\d+)?\s*[%％]?\s*[(（]含[)）]",t)
                          if start<=z.start() and z.end()<=end]
            examples.append(dict(index=i+1, text=x, operator_may_conflict=boundaries))
        children.append(dict(label=cut(t,member[0],edge.start()), scope=member, intro=ctx.span(t,edge,1),
                             examples=examples, exhaustive=False if "但不限于" in edge[1] else None))
    return dict(cue=ctx.span(t,header), logic="any" if header[1] else "unresolved", members=children)


def tree(c, data):
    """Classify only descriptive list members. An explicit embedded duty is never discarded."""
    t, clauses = c["T"]["span"][2], data["cards"]
    transfers = {}
    for card in clauses:
        group = nested(t,c,card)
        if not group:
            continue
        e = card["event"]
        card["classification"] = group
        for actor in e["actors"]:
            note(card, "classification_subject", actor)
        e["actors"], card["subjects"]["resolved"] = [], []
        e["conditions"] = [m["label"] for m in group["members"]]
        e["condition_logic"] = "或" if group["logic"]=="any" else "列项待核"
        change(card,"classification_not_action_owner")
        change(card,"nested_classification_review",True)
        for ix, item in enumerate(group["members"]):
            for row in clauses:
                event = row["event"]
                if not dec.contains(item["scope"],event["focus"]):
                    continue
                if OVERRIDE.search(dec.around(t,event["focus"],dec.SMALL)[2]) or event["mode"]!="标准":
                    change(row, "embedded_mandate_review",True)
                    continue
                transfers[row["id"]] = (card["id"], ix)
    clean = []
    for item in clauses:
        if item["id"] in transfers:
            key, ix = transfers[item["id"]]
            data["detached"].append(dict(reason="classification_evidence", original=item, parent=key, member=ix))
        else:
            clean.append(item)
    data["cards"] = clean


def actor_set(t, card):
    e = card["event"]
    # "均" establishes the shared predicate. Preserve embedded choices rather than converting
    # "X or Y" into two unconditional duties. Retain the raw set even if too complex to split.
    if not e["cue"] or not e["actors"]:
        return
    h = e["focus"]
    a = min(v[0] for v in e["actors"])
    b = max(v[1] for v in e["actors"])
    gap = t[b:h[0]]
    if not re.fullmatch(r"均(?:应当|应|必须|可|可以|不得|不应)",gap):
        return
    whole = cut(t,a,b)
    links = [ctx.span(t,m) for m in LINK.finditer(t,a,b)]
    pieces = roles.split(whole,t,LINK)
    if len(pieces)<2 or not all(ENTITY.search(x[2]) for x in pieces):
        return
    note(card,"coordinated_actors",whole,parts=pieces,connectors=links)
    e["actors"] = card["subjects"]["resolved"] = pieces
    if any(x[2] in ("或者","或") for x in links):
        change(card,"mixed_actor_scope",True)
    change(card,"coordinated_actors")


def recipient_guard(t, card):
    e,h = card["event"],card["event"]["focus"]
    keep = []
    for v in e["recipients"]:
        if h[2] in ("遵守","依据","适用于") or t[v[1]:].startswith(("举办","组织","制定","批准")):
            note(card,"basis_or_organizer",v)
        elif h[2] in ("参加","组织","审查","确认","核实","核验","评估","复核","查验"):
            note(card,"activity_or_reviewed_party",v)
        elif h[2] == "颁发" and not re.search(r"(?:向|给|为)$", t[:v[0]]):
            note(card,"intended_beneficiary",v)
        else:
            keep.append(v)
    e["recipients"] = keep
    if any(occ.REFERENCE.fullmatch(v[2]) or re.fullmatch(r"本(?:规定|条例|办法|规则|法|通告)",v[2])
           for v in e["actors"]):
        for v in e["actors"]:
            note(card,"source_instead_of_agent",v)
        e["actors"],card["subjects"]["resolved"] = [],[]
        change(card,"article_not_actor",True)
    actor_set(t, card)


def lexical_scope(t, card):
    e,h = card["event"],card["event"]["focus"]
    if h[2].startswith("重新") and len(h[2])>=4:
        note(card,"predicate_qualifier",cut(t,h[0],h[0]+2))
        e["focus"] = cut(t,h[0]+2,h[1])
    if e["mode"]=="可" and (not e["cue"] or re.fullmatch("如果需要|必要时|如有必要|如需要",e["cue"][2])) and not re.search(
            "可|有权|允许",dec.around(t,h,dec.SMALL)[2]):
        note(card,"unproven_permission",h)
        e["mode"] = "未知"
        e["cue"] = None
        change(card,"unexpressed_modal",True)
    if h[2] == "组织" and len(card["bodies"]) == 1:
        body = card["bodies"][0]
        m = re.fullmatch(r"组织对([^，。；,;]{2,30})进行(管理|检查|评估|审查|监督|培训|核验)",body[2])
        if m and body[0] == h[0]:
            note(card, "organizing_action",h)
            note(card, "activity_object",cut(t,body[0]+m.start(1),body[0]+m.end(1)))
            e["focus"] = cut(t,body[0]+m.start(2),body[0]+m.end(2))
            change(card,"embedded_action_boundary",True)
    if h[2] in {"审查", "核对", "查验", "复核"} and len(card["bodies"])==1:
        body = card["bodies"][0]
        if dec.contains(body,h):
            s, b = h[1], body[1]
            parts = []
            for v in roles.split(cut(t,s,b),t,LINK) if s<b else []:
                prefix = re.match(r"[^，。；、]{1,12}?(?:人|单位|企业)的",v[2])
                start = v[0]+prefix.end() if prefix else v[0]
                # A trailing proposition introduced by 证明其 belongs to the purpose/evidence.
                stop = t.find("证明其",start,v[1])
                stop = stop if stop!=-1 else v[1]
                if start>=stop or not re.search("(?:" + DOC.pattern + ")$", t[start:stop]):
                    continue
                parts.append(cut(t,start,stop))
            if len(parts)>1:
                e["materials"] = unique(parts)
                note(card,"document_scope",body,parts=parts)
                change(card,"reviewed_documents")
    if h[2] in {"安排","重新安排","确定"}:
        kept = []
        for v in e["times"]:
            if v[0]>=h[1] and v[2].endswith("时间"):
                note(card,"scheduled_object",v)
            else:
                kept.append(v)
        e["times"] = kept
    if len(e["actors"])==1:
        v = e["actors"][0]
        if m := re.fullmatch(r"(符合《[^》]+》[^，。;]{1,25}?(?:条件|要求))的(?:人员|个人|机构|单位)",v[2]):
            qual = cut(t,v[0],v[0]+m.end(1))
            e["conditions"] = unique(e["conditions"]+[qual])
            note(card,"qualified_actor",qual)
    if h[2] in {"参加","从事","申请"}:
        for v in e["conditions"]:
            if "包括" in v[2]:
                note(card,"inclusive_definition",v)
    if h[2] in {"签注","签发","颁发"}:
        conds = []
        for v in e["conditions"]:
            if re.match(r"按(?:照)?.{1,18}(?:规则|规定|办法|要求)",v[2]):
                note(card,"normative_basis",v)
            else:
                conds.append(v)
        e["conditions"]=conds
    if h[2]=="颁发":
        for b in card["bodies"]:
            m = re.search(r"带有“[^”]{1,18}”限制的[\u4e00-\u9fff]{1,14}(?:执照|证书|合格证)",b[2])
            if m:
                v = cut(t,b[0]+m.start(),b[0]+m.end())
                e["materials"]=unique([x for x in e["materials"] if not dec.overlaps(x,v)]+[v])
                change(card,"credential_restriction",True)


def supplemental(c, data):
    t = c["T"]["span"][2]
    retained = []
    for card in data["cards"]:
        e,h = card["event"],card["event"]["focus"]
        region = dec.around(t,h,dec.SMALL)
        isolated = False
        if h[2] in ("适用","适用于") and re.search(r"本(?:规则|条例|规定|办法|法|规程|标准)适用",region[2]):
            isolated = "scope_of_document"
        if h[2] in ("确定","评估","核查","查明","检查","验证") and re.fullmatch(
                r"(?:以|以便|用以|用于|为|为了)",t[region[0]:h[0]].strip()) and not OVERRIDE.search(region[2]):
            isolated = "purpose_or_result"
        if isolated:
            data["detached"].append(dict(reason=isolated, original=card))
        else:
            retained.append(card)
    data["cards"] = retained


def missed_instruction(t, data):
    """An uncovered imperative in a numbered procedure is a hypothesis, never a mandate."""
    cards = data["cards"]
    seen = [x["event"]["focus"] for x in cards]
    for marker in MARKED.finditer(t):
        start = marker.end()
        m = re.match(r"(确保|督促|要求)([^，。；()（）]{2,14}?(?:申请人|持有人|责任人|当事人|单位|人员)|申请人|持有人|当事人)"
                     r"(?:按照要求|按要求|如实|及时|认真|正确)?(填写|提交|核对|签署|出具|提供|报告|报送)"
                     r"(?:完成)?([^，。；\n]{1,35}?(?:申请表|报告|文件|证明|材料|清单|协议))(?:的[^。；\n]{1,12})?[。；]",
                     t[start:])
        if not m:
            continue
        loc = cut(t,start,start+m.end()-1)
        if (any(dec.overlaps(loc,z["span"]) for z in data["zones"]) or
                any(dec.overlaps(loc,x) for x in seen) or
                re.search(r"不得|不应|不必|无须|禁止",loc[2])):
            continue
        op, actor, inner, doc = [cut(t,start+m.start(i),start+m.end(i)) for i in range(1,5)]
        site = dict(id="procedure", source={k:data["source"][k] for k in
                    ("unit_id","doc_version_id","body_sha256","file_sha256")},event=dict(cue=None))
        parent = st.subordinate(t, site, op, None,"未知","procedure_candidate")
        del parent["parent"]
        parent["bodies"] = [loc]
        change(parent,"actor_unresolved",True)
        child = st.subordinate(t, parent, inner, actor, "承接", "embedded_procedure", docs=[doc])
        child["bodies"] = [loc]
        parent["child_ids"] = [child["id"]]
        for z in (parent,child):
            change(z,"model_omission_unreviewed",True)
            cards.append(z)
    cards.sort(key=lambda x:x["event"]["focus"])


def revise(c, source, primary):
    t = c["T"]["span"][2]
    data = occ.apply(c,source,primary)
    before = {x["id"]:x for x in source["cards"]}
    tree(c,data)
    supplemental(c,data)
    missed_instruction(t,data)
    for card in data["cards"]:
        recipient_guard(t,card)
        lexical_scope(t,card)
        e = card["event"]
        card["scope"]["within"],card["scope"]["join"] = e["conditions"],e["condition_logic"]
        prior = before.get(card["id"])
        changed = prior is None or prior!=card
        if changed:
            card["revision_before"] = None if not prior else prior["event"]
            card["barriers"] = sorted(set(card["barriers"])|{"post_trial_recheck"})
            card["status"]="needs_review"
        roles.refresh_disagreements(card)
        ensure(not card["human_approval"] and not card["version_approval"], "Unexpected authority")
    data["reported_status"]="source_only"
    return data
