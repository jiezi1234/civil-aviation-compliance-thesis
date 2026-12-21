"""Check dependencies, action choices and the targets of structural lists. No inherited verdicts."""
from collections import defaultdict
from copy import deepcopy
import re
from caac_whole_tasks import sg, ensure
from caac_clause_audit import ALTERNATIVE, CONJUNCTION


def tag(card,*why):
    card["barriers"]=sorted(set(card["barriers"]).union(why))


def revision(card,reason):
    card["repairs"]=sorted(set(card["repairs"])|{reason})


def parent_links(cards):
    anchors=defaultdict(set)
    for r in cards:
        for h in (r["event"]["focus"],r["proposed"]):
            anchors[tuple(h)].add(r["id"])
    proposed={}
    for r in cards:
        h=r["parent_hint"]
        r["parent"]=None
        if h:
            choices=anchors[tuple(h)]-{r["id"]}
            if len(choices)==1:
                proposed[r["id"]]=next(iter(choices))
            else:
                tag(r,"unresolved_parent")
    for r in cards:
        ids=set()
        current=r["id"]
        while current in proposed:
            if current in ids:
                tag(r,"parent_cycle")
                break
            ids.add(current)
            current=proposed[current]
        else:
            r["parent"]=proposed.get(r["id"])
        if r["parent"]:
            tag(r,"check_subordinate_scope")


def _operator(t,a,b):
    h,k=a["event"]["focus"],b["event"]["focus"]
    if h[1]>=k[0]:
        return None
    between=t[h[1]:k[0]]
    direct=between.strip()
    if ALTERNATIVE.fullmatch(direct):
        return ("或",sg.span(t,h[1],k[0],between))
    if CONJUNCTION.fullmatch(direct):
        return ("且",sg.span(t,h[1],k[0],between))
    return None


def action_groups(t,cards,structure):
    """Do not flatten A or B. Group identifiers are local to a channel and a clause."""
    n=len(cards)
    edges=defaultdict(list)
    proposed=defaultdict(list)
    def add(x,y,op,origin,evidence=None):
        if x!=y:
            edges[(min(x,y),max(x,y))].append(dict(op=op,origin=origin,evidence=evidence))
    for i,c in enumerate(cards):
        c["group_id"]=None
        c["standalone"]=False
        if c["group_hint"] is not None:
            proposed[c["channel"],c["group_hint"]].append(i)
    for ids in proposed.values():
        if len(ids)==1:
            tag(cards[ids[0]],"dangling_group")
        for i,j in zip(ids,ids[1:]):
            op={cards[k]["event"]["action_logic"] for k in (i,j)}-{"单","未知"}
            phrase=t[cards[i]["event"]["focus"][1]:cards[j]["event"]["focus"][0]]
            if len(op)!=1 or re.search(r"[。；;\n]",phrase):
                tag(cards[i],"unresolved_group")
                tag(cards[j],"unresolved_group")
                continue
            add(i,j,next(iter(op)),"model")
    for i in range(n-1):
        a,b=cards[i:i+2]
        op=_operator(t,a,b)
        if op and a["parent"]==b["parent"] and a["event"]["kind"]==b["event"]["kind"]:
            add(i,i+1,op[0],"literal",op[1])
        elif not op:
            frag=t[a["event"]["focus"][1]:b["event"]["focus"][0]]
            if (ALTERNATIVE.search(frag) and not re.search(r"[。；;：]",frag)
                    and len(frag)<=26 and (a["i"]==b["i"] or frag.strip().startswith(("，或",",或")))):
                tag(a,"check_choice_scope")
                tag(b,"check_choice_scope")
    for g in structure["lists"]:
        if g["choice"] and g["type"]=="work":
            rows=[[i for i,c in enumerate(cards) if c["i"] in item["ids"]] for item in g["members"]]
            if rows and all(len(row)==1 for row in rows):
                for a,b in zip(rows,rows[1:]):
                    add(a[0],b[0],"或","work_list",g["intro"])
            else:
                for row in rows:
                    for i in row:
                        tag(cards[i],"unresolved_choice_list")
    # Connected components retain pairwise operators. Mixed logic is never collapsed to conjunction.
    neighbors=defaultdict(set)
    for i,j in edges:
        neighbors[i].add(j)
        neighbors[j].add(i)
    groups=[]
    used=set()
    for start in sorted(neighbors):
        if start in used:
            continue
        queue=[start]
        ids=set()
        while queue:
            i=queue.pop()
            if i not in ids:
                ids.add(i)
                queue.extend(neighbors[i]-ids)
        indices=sorted(ids)
        used.update(ids)
        gid=cards[start]["id"]+"/group"
        members=[cards[i]["id"] for i in indices]
        links=[]
        ops=set()
        for (i,j),evidence in sorted(edges.items()):
            if i not in ids:
                continue
            explicit={x["op"] for x in evidence if x["origin"]!="model"}
            claimed={x["op"] for x in evidence}
            if explicit and explicit!=claimed:
                for k in (i,j):
                    tag(cards[k],"operator_contradiction")
            live=explicit or claimed
            ops.update(live)
            links.append(dict(left=cards[i]["id"],right=cards[j]["id"],evidence=evidence))
        op=next(iter(ops)) if len(ops)==1 else "复合"
        for i in indices:
            c=cards[i]
            c["group_id"]=gid
            if c["event"]["action_logic"]!=op:
                revision(c,"connected_operator")
            c["event"]["action_logic"]=op
            if op in ("或","复合"):
                tag(c,"joint_scope_required")
            if all(z["origin"]=="model" for link in links for z in link["evidence"]):
                tag(c,"operator_not_located")
        groups.append(dict(id=gid,members=members,operator=op,links=links,approved=False))
    for c in cards:
        report=c["event"]["action_logic"]
        if c["group_id"] is None and report in ("或","且","复合"):
            tag(c,"operator_without_peers")
        if ALTERNATIVE.search(c["event"]["focus"][2]):
            tag(c,"unsplit_choice")
        a,b,_=c["event"]["focus"]
        if c["group_id"] is None and (
                re.match(r"^(?:或者|或是|或|抑或)[\u4e00-\u9fff]{2,}",t[b:b+15])
                or re.search(r"[\u4e00-\u9fff]{2,}(?:或者|或是|或|抑或)$",t[max(0,a-15):a])):
            tag(c,"possible_choice")
        c["standalone"]=bool(not c["group_id"] and not c["parent"] and report=="单"
                             and not any(any(q in z for q in ("choice","group","parent","composite")) for z in c["barriers"]))
    return groups


def list_links(t,structure,cards,attrs):
    """Only directly scoped, unambiguous material/trigger lists can fill a field."""
    results=[]
    for g in structure["lists"]:
        membership=[dict(item=x["node"],fragments=x["ids"],actions=[
            c["id"] for c in cards if c["i"] in x["ids"]]) for x in g["members"]]
        typ=g["type"]
        heads=[c for c in cards if c["i"] in g["heading"]]
        out=dict(id=g["id"],type=typ,members=membership,attached=None,reason=None,
                 targets=[c["id"] for c in heads],operator=None)
        results.append(out)
        if typ in ("work","unspecified"):
            if typ=="work" and any(not x["actions"] for x in membership):
                out["reason"]="incomplete_work_list"
            continue
        if len(heads)!=1:
            out["reason"]="ambiguous_list_target"
            continue
        parent=heads[0]
        contents=[x["text"] for x in g["members"]]
        if (any(not x["text"] or x["nested"] for x in g["members"]) or
                any(x["actions"] for x in membership) or
                any(attrs[str(i)]["cue"] for x in g["members"] for i in x["ids"])):
            out["reason"]="mixed_list"
            tag(parent,"mixed_list")
            continue
        event=parent["event"]
        if (typ=="materials" and not re.search(r"提交|提供|附具|报送|出示|上传|携带|交验|备齐|报交|填写|递交|持有",event["focus"][2])):
            out["reason"]="ambiguous_list_target"
            tag(parent,"check_list_target")
            continue
        field="conditions" if typ=="trigger" else "materials"
        prior=deepcopy(event[field])
        # Retain non-overlapping context, never silently replace a different role or outer antecedent.
        others=[p for p in prior if not any(max(p[0],q[0])<min(p[1],q[1]) for q in contents)
                and not re.fullmatch(r"(?:有|出现|具有|存在)?(?:下列|以下).{0,12}(?:之一|任一)(?:的)?",p[2])]
        out.update(attached=parent["id"],field=field,earlier=prior,
                   operator="或" if g["choice"] else "未知",items=contents,outer=others)
        event[field]=sorted(others+contents)
        if typ=="trigger":
            event["condition_logic"]="复合" if others and g["choice"] else out["operator"]
            parent["conditional"]=True
            if others or not g["choice"]:
                tag(parent,"check_condition_operator")
        if prior!=event[field]:
            revision(parent,"direct_list_binding")
            tag(parent,"check_list_scope")
    return results
