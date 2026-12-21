"""Structural evidence and a bounded second look, independently of references and annotations."""
from collections import defaultdict
import re

import caac_clause_meaning as schema
from caac_whole_tasks import sg

CUE = re.compile(r"(?:应当|必须|不得|严禁|禁止|可以|有权|无须|无需|不受|不适用|不必|免于|按[^，。；]{0,18}执行|除[^，。；]{1,18}外)")
MODAL_ONLY = re.compile(r"应当|应|必须|可以|可|须|不得|不得擅自|严禁|禁止|应予|不准|有权|负责")
LIST_TRIGGER = re.compile(r"(?:下列|以下|如下|这些)(?:[^，。；：]{0,14})(?:情形|行为|情况|事项|条件)(?:中)?(?:之一|任一|任何一项|之一者|的[，,])")
LIST_MATERIAL = re.compile(r"(?:(?:提交|提供|附具|报送|出示|上传|携带|交验|备齐|报交|填写|递交|持有)[^；。]{0,24}(?:资料|材料|凭证|文件|证明|证件|信息|单据))")
LIST_HEAD = re.compile(r"(?:下列|以下|如下|这些|各项)[^，。；：:]{0,16}(?:工作|行为|任务|职责|措施|活动|事项|业务|义务)[：:]?\s*$")
CONDUCT = re.compile(r"(?:实施|从事|进行|负责|履行|承担|开展|采取|包括|有|分为|做|组织|参与|执行|办理)(?:下列|以下|如下|这些|各项)")
ALTERNATIVE = re.compile(r"或者|或是|抑或|任选|择一|二选一|或(?!者)")
CONJUNCTION = re.compile(r"(?:、|和|与|及|以及|并|并且|且|同时|并同时|并应当|并不断|并及时|还应当|且应当)")
PURE = {"定义","说明","目的","范围"}
# A reference to the text's enactment is not a new operational duty.
ENACT = re.compile(r"^(?:第[一二三四五六七八九十\d]+条)?\s*(?:为了?|根据|依据)[^。；]{2,300}?(?:特此|特)?制[订定][^。；]{0,80}?(?:办法|规则|规定|条例|细则|通知|方案|制度|指南|规程)[。；]?\s*$")


def operative(u):
    return bool(set(u["uses"]) & schema.OPERATIVE)


def geometry(t,index):
    """Type only structurally explicit lists. Soft inferences remain inspectable, with their evidence."""
    nodes=index["nodes"]
    leaves=index["leaves"]
    by_piece={x["i"]:[] for x in leaves}
    groups=[]
    for n in nodes:
        if n["kind"]!="list":
            continue
        intro=nodes[n["intro"]] if n["intro"] is not None else None
        left=intro["start"] if intro else n["start"]
        lead=t[left:n["start"]]
        typ="unspecified"
        if LIST_TRIGGER.search(lead):
            typ="trigger"
        elif LIST_MATERIAL.search(lead):
            typ="materials"
        elif LIST_HEAD.search(lead) and CONDUCT.search(lead):
            typ="work"
        heading=[x["i"] for x in leaves if left<=x["span"][0]<n["start"]]
        members=[]
        for item in n["children"]:
            it=nodes[item]
            start=it["marker"][1]
            raw=t[start:it["stop"]]
            body=raw.strip(" \t\r\n　：:，,；;。")
            value=None
            if body:
                a=start+raw.index(body)
                value=sg.span(t,a,a+len(body),body)
            ids=[x["i"] for x in leaves if item in x["items"]]
            for i in ids:
                by_piece[i].append(n["id"])
            members.append(dict(node=item,ids=ids,text=value,nested=any(nodes[k]["kind"]=="list" for k in it["children"])))
        groups.append(dict(id=n["id"],type=typ,heading=heading,
                           intro=sg.span(t,left,n["start"],lead) if lead.strip() else None,
                           members=members,choice=bool(re.search("之一|任一|任选|择一",lead))))
    return dict(lists=groups,by_piece=by_piece)


def attributes(t,index,shape):
    lists={g["id"]:g for g in shape["lists"]}
    by_intro={i:g["type"] for g in shape["lists"] for i in g["heading"]}
    tail=defaultdict(list)
    for code,p in index["issues"]:
        for l in index["leaves"]:
            if l["span"][0]<=p<l["span"][1]:
                tail[l["i"]].append(code)
                break
    result={}
    enact=bool(ENACT.fullmatch(t.strip()))
    for x in index["leaves"]:
        i=x["i"]
        a,b,q=x["span"]
        item=shape["by_piece"][i]
        group=lists[item[-1]] if item else None
        typ=group["type"] if group else None
        result[i]=dict(structure=tail[i],list_role=typ,heading=by_intro.get(i),
                       cue=bool(CUE.search(q)),enacting=enact)
    return result


def guard(x,a,attr):
    """Hard exclusions still appear in the reverse audit. Never discard the source proposal."""
    e=a["event"]
    _,_,h=e["focus"]
    q=x["span"][2]
    if MODAL_ONLY.fullmatch(h):
        return "modal_without_action"
    if attr["enacting"] and h.startswith(("制定","制订")):
        return "enactment_only"
    if attr["heading"]=="work" and LIST_HEAD.search(q) and CONDUCT.search(q):
        # Only exclude the list operator itself. An earlier independent verb can be genuine.
        match=CONDUCT.search(q)
        offset=match.start()+x["span"][0]
        if e["focus"][0]<=offset<e["focus"][1]:
            return "list_introduction"
    if attr["list_role"] in ("materials","trigger"):
        # Mixed items may impose their own duty; a modal inside a quoted title is insufficient.
        core_start=e["focus"][0]-x["span"][0]
        prefix=q[:core_start+len(h)]
        if not CUE.search(re.sub(r"《[^》]*》","",prefix)) or prefix.endswith(("未"+h,"未能"+h)):
            return "listed_"+attr["list_role"]
    return None


def signals(u,other,x,attr):
    """Independent text-to-action probes. Report omissions even when both readers agree."""
    alerts=set(attr["structure"])
    acts=u["actions"]
    if "未定" in u["uses"]:
        alerts.add("unclassified")
    if operative(u)!=bool(acts):
        alerts.add("function_conflict")
    if (attr["cue"] and not acts and not u["targets"] and not set(u["uses"])<=PURE
            and not attr["list_role"] in ("trigger","materials")):
        alerts.add("unexplained_cue")
    if attr["list_role"]=="work" and not acts and set(u["uses"]) & {"行为","子行为","后果","未定"}:
        alerts.add("missing_item_action")
    for a in acts:
        if excluded:=guard(x,a,attr):
            alerts.add(excluded)
        if a["issues"] and set(a["issues"])&{"exemption_conflict","prohibition_conflict","missing_group","bad_group"}:
            alerts.add("polarity_or_group")
        h=a["event"]["focus"]
        if ALTERNATIVE.search(h[2]):
            alerts.add("combined_alternatives")
        if a["parent"] is None and "子行为" in u["uses"]:
            alerts.add("parent_disputed")
    if other:
        def keys(z):
            return {(tuple(a["event"]["focus"]),a["event"]["kind"]) for a in z["actions"]}
        if keys(u)!=keys(other):
            alerts.add("different_actions")
        if operative(u)!=operative(other) or bool("后果" in u["uses"])!=bool("后果" in other["uses"]):
            alerts.add("different_functions")
        if not acts and not other["actions"] and (
                ("条件" in u["uses"] and "材料" in other["uses"]) or
                ("条件" in other["uses"] and "材料" in u["uses"])):
            alerts.add("limiter_conflict")
        for a in acts:
            for b in other["actions"]:
                if a["event"]["focus"]==b["event"]["focus"] and any(
                        a["event"][field]!=b["event"][field] for field in ("mode","action_logic")):
                    alerts.add("different_modality_or_logic")
    return alerts


def same_heads(u,v):
    """A contextual qualifier alone is not evidence of a missing action."""
    if len(u["actions"])!=len(v["actions"]):
        return False
    for a,b in zip(u["actions"],v["actions"]):
        p,q=a["event"],b["event"]
        if (p["mode"],p["kind"])!=(q["mode"],q["kind"]):
            return False
        h,k=sorted((p["focus"],q["focus"]),key=lambda s:s[0])
        if h==k:
            continue
        if h[1]!=k[1] or not re.fullmatch(r"应当|不得|可以|必须|依法|负责|进行|有权予以|应立即",h[2][:k[0]-h[0]]):
            return False
    return True


def plan(index,attributes,reads):
    """One focused call at most per clause. Scope is computed before the local reply exists."""
    by_id={k:{u["i"]:u for u in d["units"]} for k,d in reads.items() if k!="local"}
    issues=defaultdict(set)
    for k in by_id:
        for e in reads[k]["issues"]:
            if e["i"] and (e["code"].startswith("action_") or e["code"] in
                    {"kind_function_mismatch","missing_parent","duplicate_predicate",
                     "unaccounted_fragment","duplicate_fragment","bad_reason","bad_targets"}):
                issues[e["i"]].add(e["code"])
    todo=[]
    for x in index["leaves"]:
        i=x["i"]
        u=by_id["whole"][i]
        v=by_id.get("blind",{}).get(i)
        attr=attributes[i]
        reasons=signals(u,v,x,attr) | issues[i]
        if v:
            reasons.update(signals(v,u,x,attr))
            if same_heads(u,v):
                reasons.discard("different_actions")
            if (not (u["actions"] or v["actions"] or operative(u) or operative(v) or attr["cue"])
                    and "未定" not in u["uses"] and attr["list_role"]!="work"):
                # A nonliteral action in a second read of a nonoperative piece is still logged.
                reasons.difference_update({"action_not_in_source","action_bad_kind_or_mode"})
        if not u["actions"] and not u["targets"] and not set(u["uses"])<=PURE and not attr["list_role"]:
            if re.search(r"(?:应当|可以|必须|不得|有权|无须|无需|不受|按[^\s。；]{0,18})[^。；]{0,22}(?:执行|办理|处理|提供)[。；]?\s*$",x["span"][2]):
                reasons.add("missing_predicate")
        if (u["actions"] and not any(a["event"]["action_logic"]=="或" for a in u["actions"])
                and re.search(r"(?:应当|必须|可以|应|不得)[\u4e00-\u9fff]{2,5}(?:或者|或)[\u4e00-\u9fff]{2,8}(?:[，。；]|$)",x["span"][2])):
            reasons.add("possible_choice")
        if attr["enacting"] and reasons=={"enactment_only"}:
            reasons.clear()
        if attr["list_role"]=="work" and x["items"] and index["nodes"][x["items"][-1]]["start"]==x["span"][0]:
            node=x["items"][-1]
            ids=[z["i"] for z in index["leaves"] if node in z["items"]]
            if not any(by_id["whole"][j]["actions"] for j in ids):
                reasons.add("unexplained_work_item")
        # Operator lost from the proposed structure, or a delegated predicate buried in a body.
        if len(u["actions"])>1 and not any(a["event"]["action_logic"]=="或" for a in u["actions"]):
            if any(ALTERNATIVE.search(x["span"][2][a["event"]["focus"][1]-x["span"][0]:
                    b["event"]["focus"][0]-x["span"][0]]) for a,b in zip(u["actions"],u["actions"][1:])):
                reasons.add("possible_choice")
        if len(u["actions"])<=1 and re.search(r"(?:督促|委托|责令|要求|指定|通知|提请|责成)(?:其|[^\s，。；]{1,20}?(?:单位|人员|公司|部门|机关|机构|组织|政府))[^，。；]{2,}",x["span"][2]):
            reasons.add("possible_delegation")
        if reasons:
            todo.append(dict(i=i,reasons=sorted(reasons)))
    return todo
