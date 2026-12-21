"""Resolve anchored proposals without unioning all verbs or treating a second prompt as a third model."""
from collections import defaultdict
from copy import deepcopy
import re

from caac_actions import WORDS
from caac_event_boundaries import TYPES
import caac_whole_align as align
import caac_whole_structure as legacy
from caac_whole_tasks import sg, ensure
import caac_clause_audit as audit

MODES = {"须":"应","应":"应","应当":"应","必须":"应","不得":"禁","不准":"禁",
         "严禁":"禁","禁止":"禁","可以":"可","有权":"可","方可":"可"}
FORBID = re.compile(r"^不(?!得|准)|^未|^免|^无[须需]|^毋须")
DISPOSITION = re.compile(r"违规|违[反法纪]|情节严重|拒不|不履行|造成.{0,6}后果|无故|问责|追责|依法予以|依法[吊暂]|\b处罚")
CONSEQUENCES = set(TYPES) - {"停止","暂停","处"}
LIGHT_ACTION = re.compile(r"(?:[\u4e00-\u9fff]{1,4})(?:分析|复核|约谈|调查|检查|鉴定|评估|核查|审查|核实|核验|登记|检测|统计|审计|评审|考核|检验|测试)")
METHODS = re.compile(r"(?:采用|采取|通过|以)([^。；：]{2,64}?)等?(?:方式|形式|手段|方法)(?=予以|进行|加以|[\u4e00-\u9fff]{2,})")
OVERLAP = re.compile(r"或是|或者|或|以及|并且|并|和|与|且|、")
ROLES = tuple(audit.schema.ROLES.values())


def stricter_head(t,leaf,a):
    """Only trim a literal, unambiguous qualifier. Never splice two spans or drop an exemption."""
    e=a["event"]
    h=e["focus"]
    if a["exemption"] or FORBID.search(h[2]):
        return h
    start,end,q=h
    if not q.startswith(("给予","自动")):
        changed=align.canon(t,h,a["body"])
        if leaf["span"][0]<=changed[0]<changed[1]<=leaf["span"][1] and (
                h[0]<=changed[0] and changed[1]<=h[1] or
                h[2]=="进行" and a["body"][0]<=changed[0] and changed[1]<=a["body"][1]):
            start,end,q=changed
    if q not in WORDS:
        adv=legacy.ADV.fullmatch(q)
        if adv and adv[2] not in ("人员","部门","单位","组织者") and adv[2] in WORDS:
            start+=adv.start(2)
            q=adv[2]
    control=re.fullmatch(r"(督促|责令|要求|通知|委托|责成|提请|指派)([\u4e00-\u9fff]{2,4})",q)
    if control and control[2] in WORDS and q not in WORDS:
        end=start+len(control[1])
        q=control[1]
    # Only strip a light verb if the remainder is itself a predicate. Do not trim '无需' or '未'.
    aux=re.fullmatch(r"(?:进行|予以|给予|决定|开展|完成)([\u4e00-\u9fff]{2,6})",q)
    if aux and (aux[1] in WORDS or aux[1] in CONSEQUENCES or LIGHT_ACTION.fullmatch(aux[1])):
        start+=aux.start(1)
        q=aux[1]
    # Split-off an object only if the original action lexicon supplies one initial verb.
    prefixes=[p for p in WORDS if len(p)>=2 and q.startswith(p) and len(q)>=len(p)+2]
    if (len(prefixes)==1 and q not in WORDS and not OVERLAP.search(q)
            and (e["kind"]!="后果" or prefixes[0] in CONSEQUENCES)):
        p=prefixes[0]
        rest=q[len(p):]
        if rest not in WORDS or (p in ("发布","出具","签发","颁发","印发","报送") and
                                   rest.endswith(("告","报告","文件","通知","证件"))):
            if not any(rest.startswith(z) and z!=rest for z in WORDS):
                end=start+len(p)
    return sg.span(t,start,end,t[start:end])


def category(t,index,leaf,event):
    """The effect of the act and whether it is discretionary are separate decisions."""
    h=event["focus"]
    node=index["nodes"][leaf["node"]]
    sentence=index["nodes"][node["parent"]]
    around=t[sentence["start"]:sentence["stop"]]
    if ((h[2] in CONSEQUENCES and
         (event["mode"]=="处罚" or re.search(r"警告|责令|依法|处罚|罚款|吊销|没收|撤销|违法|违规",around)))
            or (h[2] in {"取消","中止","停止","暂停","关闭","追究","追责问责","暂扣","吊销","撤销"}
                and DISPOSITION.search(around))):
        return "后果"
    return event["kind"]


def candidate(t,index,leaf,attr,k,u,action):
    a=deepcopy(action)
    e=a["event"]
    original=e["focus"]
    h=e["focus"]=stricter_head(t,leaf,a)
    fixes=[]
    flags=list(a["issues"])
    if not audit.operative(u):
        flags.append("nonoperative_label")
    if original!=h or original!=a["original"]:
        fixes.append("predicate_boundary")
        flags.append("check_roles_after_change")
    if e["cue"] and MODES.get(e["cue"][2]) not in (None,e["mode"]) and e["mode"]!="未知":
        flags.append("cue_disagrees")
    kind=category(t,index,leaf,e)
    if kind!=e["kind"]:
        e["kind"]=kind
        fixes.append("consequence_evidence")
        flags.append("check_roles_after_change")
    if a["exemption"] and e["mode"] in ("应","禁"):
        e["mode"]="未知"
        flags.append("exemption_conflict")
    if not a["body"][0]<=h[0]<h[1]<=a["body"][1]:
        a["body"]=h
        flags.append("body_reduced")
    if OVERLAP.search(h[2]):
        flags.append("possible_composite")
    if "子行为" in u["uses"] and a["parent"] is None:
        flags.append("parent_unspecified")
    if e["mode"]=="未知":
        flags.append("unknown_mode")
    blocked=audit.guard(leaf,action,attr) or audit.guard(leaf,a,attr)
    if not blocked and any(m.start()<=h[0]<h[1]<=m.end(1) for m in METHODS.finditer(t)):
        blocked="listed_method"
    # A preparatory step ending in '后' may still be an act. Send the passive condition to review.
    a.update(channel=k,ref=k+"/"+str(a["row"]),repairs=fixes,issues=sorted(set(flags)),
             disposition="excluded" if blocked else "held",reason=blocked or "no_independent_support")
    return a


def conflict_head(a,b):
    x,y=a["event"]["focus"],b["event"]["focus"]
    return max(x[0],y[0])<min(x[1],y[1])


def signature(a):
    return tuple(a["event"]["focus"]),a["event"]["kind"]


def gather(t,data,channels):
    index=data["tree"]
    attrs=data["attributes"]
    units=defaultdict(dict)
    rows=[]
    refused=[]
    for k in channels:
        read=data["readings"][k]
        for u in read["units"]:
            i=u["i"]
            units[i][k]=u
            for a in u["actions"]:
                rows.append(candidate(t,index,index["leaves"][i-1],attrs[str(i)],k,u,a))
        for r in read["rejected"]:
            refused.append(dict(**r,channel=k,ref=k+"/"+str(r["row"]),disposition="invalid"))
    return units,rows,refused


def choose(t,data,channels):
    units,rows,refused=gather(t,data,channels)
    selected=[]
    by_key=defaultdict(list)
    for r in rows:
        if r["disposition"]!="excluded":
            by_key[signature(r)].append(r)
    # Priority is deterministic. The first reading wins unresolved overlaps; disagreement stays on the card.
    keys=sorted(by_key,key=lambda x:(min(channels.index(r["channel"]) for r in by_key[x]),x))
    for key in keys:
        group=by_key[key]
        first=group[0]
        channels_here={r["channel"] for r in group}
        i=first["i"]
        primary=units[i]["whole"]
        attr=data["attributes"][str(i)]
        e=first["event"]
        reasons=[]
        supports={k for k,u in units[i].items() if audit.operative(u)}
        hard_soft=bool(set(primary["uses"])&{"条件","材料","目的","范围","定义","依据","对象","说明","方式"})
        # A material and a condition do not become obligations merely because a predicate was proposed.
        if "whole" in channels_here:
            if (hard_soft and not supports and not attr["cue"] and not first["exemption"]
                    and attr["list_role"]!="work" and len(channels)>1
                    and (len(channels_here)==1 or set(primary["uses"])<=
                         {"范围","目的","定义","说明","条件","材料","对象","时限"})):
                for r in group:
                    r["reason"]="function_opposes_action"
                continue
            cause="primary"
        elif "blind" in channels_here and "local" in channels_here and (
                "whole" in supports or attr["cue"] or
                (attr["list_role"]=="work" and not set(primary["uses"])&{"材料","条件","方式","对象"}) or
                ("未定" in primary["uses"] and len(supports)>=2)):
            # Two Qwen passes count as one provider. Require additional independent textual evidence.
            cause="repeated_challenger"
            reasons.append("single_provider_addition")
        elif ("blind" in channels_here and "whole" in supports and "blind" in supports
              and not primary["actions"] and attr["cue"]):
            cause="identified_primary_gap"
            reasons.append("single_provider_addition")
        elif ("blind" in channels_here and "whole" in supports and attr["cue"] and
              any(audit.MODAL_ONLY.fullmatch(a["event"]["focus"][2]) and
                  a["body"][0]<=e["focus"][0]<e["focus"][1]<=a["body"][1]
                  and a["event"]["mode"]==e["mode"] for a in primary["actions"])):
            cause="modal_and_predicate"
            reasons.append("check_separate_modal")
        else:
            continue
        overlaps=[other for other in selected if conflict_head(other,first)]
        if overlaps:
            for r in group:
                r["reason"]="overlapping_variant"
            for other in overlaps:
                other["issues"].append("disputed_boundary_or_kind")
            continue
        if "whole" not in channels_here:
            reasons.append("check_roles_after_change")
        if not {"whole","blind"}<=channels_here:
            reasons.append("no_cross_provider_match")
        if len({r["event"]["mode"] for r in group})>1:
            reasons.append("disputed_modality")
        if len({tuple(r["parent"] or ()) for r in group})>1:
            reasons.append("disputed_parent")
        if len({r["event"]["action_logic"] for r in group})>1:
            reasons.append("disputed_operator")
        if any(len({sg.pack(r["event"][k]) for r in group})>1 for k in ROLES):
            reasons.append("disputed_roles")
        # Do not import votes or roles from an alternative core. Keep proposal-level evidence for review.
        first["issues"]=sorted(set(first["issues"]+reasons))
        first.update(disposition="selected",reason=cause,support=[r["ref"] for r in group])
        for r in group[1:]:
            r.update(disposition="aligned",reason="same_anchor",selected=first["ref"])
        selected.append(first)
    selected,parts=separate_choices(t,data,selected,rows)
    rows.extend(parts)
    additions=delegated(t,data,selected)
    rows.extend(additions)
    selected.extend(additions)
    selected.sort(key=signature)
    ensure(len({tuple(r["event"]["focus"]) for r in selected})==len(selected),"Duplicate accepted anchor")
    return selected,rows,refused,units


def separate_choices(t,data,selected,rows):
    """A compound action immediately governed by one modal may have two distinct action heads.

    Require two explicit predicate readings or an existing verb pair. Never split a material,
    compound actor or noun following a transitive verb. Derivatives need fresh role checks.
    """
    kept,split=[],[]
    by_ref={r["ref"]:r for r in rows}
    for r in selected:
        e=r["event"]
        a,b,q=e["focus"]
        pair=re.fullmatch(r"([\u4e00-\u9fff]{2})(或者|或是|或|并且|和|且)([\u4e00-\u9fff]{2})",q)
        attr=data["attributes"][str(r["i"])]
        readings={by_ref[k]["channel"]for k in r["support"]}
        evidence=bool(pair and ({"whole","blind"}<=readings or pair[1] in WORDS and pair[3] in WORDS))
        if (not evidence or r["exemption"] or r["parent"] or attr["list_role"] in ("trigger","materials")
                or not re.search(r"(?:应当|应该|应|必须|须|不得|可以|禁止|严禁|有权)$",t[max(0,a-4):a])
                or any(max(a,y[0])<min(b,y[1]) for field in ROLES for y in e[field])
                or any(re.search("人员|材料|记录表|证明|附件|名单|资料|表格|文件|设备|单位|组织机构",pair[z])
                       for z in (1,3))):
            kept.append(r)
            continue
        for source in r["support"]:
            by_ref[source].update(disposition="decomposed",reason="compound_predicate")
        for n in (1,3):
            start=a+pair.start(n)
            head=sg.span(t,start,start+len(pair[n]),pair[n])
            event=dict(focus=head,kind=e["kind"],mode=e["mode"],cue=e["cue"],
                       action_logic="或" if pair[2].startswith("或") else "且",
                       condition_logic="未知",**{k:[] for k in ROLES})
            ref="part/"+r["ref"]+"/"+str(n)
            split.append(dict(i=r["i"],event=event,body=r["body"],original=head,group=None,parent=None,
                         issues=["split_scope","check_roles_after_change"],channel="rule",row=None,
                         exemption=False,polarity=r["polarity"],repairs=["split_compound"],ref=ref,
                         derived_from=r["support"],disposition="selected",reason="compound_predicate",support=[ref]))
    return kept+split,split


def delegated(t,data,selected):
    """Only an explicit control predicate and a literal lexical verb inside its own phrase.

    Do not propagate the parent's actor, modality, condition, votes or authority to a child.
    """
    result=[]
    controlled={"责令","督促","要求","责成","委托","指派","提请","通知"}
    actors=re.compile(r"(?:其|本人|该单位|相关方|[^\s。；，、：]{1,16}?(?:机构|机关|部门|单位|企业|公司|政府|人员|负责人|管理人|经营人|运营人))")
    for a in selected:
        parent=a["event"]["focus"]
        if parent[2] not in controlled or a["exemption"]:
            continue
        start=parent[1]
        leaf=data["tree"]["leaves"][a["i"]-1]
        stop=min(leaf["span"][1],a["body"][1])
        raw=t[start:stop]
        actor=actors.match(raw)
        if actor:
            start+=actor.end()
        elif raw not in WORDS or parent[2] not in ("督促","委托"):
            continue
        tokens=[w for w in WORDS if len(w)>=2 and t.startswith(w,start,stop)]
        if not tokens:
            continue
        word=max(tokens,key=len)
        end=start+len(word)
        if (end<stop and t[end] in "的证书表" or
                any(max(start,r["event"]["focus"][0])<min(end,r["event"]["focus"][1])
                    for r in selected+result)):
            continue
        head=sg.span(t,start,end,word)
        event=dict(focus=head,kind="要求",mode="未知",cue=None,action_logic="单",condition_logic="未知",
                   **{k:[] for k in ROLES})
        if actor and actor[0] not in ("其","本人","该单位","相关方"):
            event["actors"]=[sg.span(t,parent[1],start,actor[0])]
        ref="control/"+a["ref"]
        result.append(dict(i=a["i"],event=event,body=sg.span(t,start,stop,t[start:stop]),
                           original=head,group=None,parent=parent,issues=["rule_child","unknown_mode",
                           "check_roles_after_change"],channel="rule",row=None,exemption=False,
                           polarity="unspecified",repairs=["embedded_child"],ref=ref,parent_ref=a["ref"],
                           disposition="selected",reason="explicit_control",support=[ref]))
    return result
