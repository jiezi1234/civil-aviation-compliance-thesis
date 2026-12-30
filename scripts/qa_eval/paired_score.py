"""Combine the pre-existing strict rubric with per-turn review and extra path diagnostics."""
from .judge import assess, base_key, inspect_turn, path_ok
from .link_results import tells_path
from .metrics import aggregate
from .protocol import check, fingerprint, norm


def line_evidence(turn,path,rows,refs=True):
    cited = {x["unit_id"] for x in turn["citations"]}
    if not path or not {u for edge in path for u in (edge["src"],edge["dst"])} <= cited:
        return False
    return tells_path(turn,path,rows,refs)


def in_range(key,path,goal,rows,cites):
    """The two independently labeled interval interiors do not contain a literal interior number."""
    if len(path)!=1 or len(goal)!=2:
        return False
    edge = path[0]
    segment = {"K05":"第十九条至第二十三条","K06":"第二百一十三条至第二百二十一条"}[key]
    if ([edge["src"],edge["dst"]]!=goal or edge["relation"]!="REFERS_TO"
        or [s[0] for s in edge["spans"][:2]]!=goal or segment not in norm(edge["spans"][0][3])):
        return False
    return all(u in rows and 0<=a<b<=len(rows[u]["body_text"]) and
               rows[u]["body_text"][a:b]==quote and
               any(c["unit_id"]==u and c["start"]<=a<b<=c["end"] for c in cites)
               for u,a,b,quote in edge["spans"])


def inspect(case,key,n,t,rows):
    if key[0] not in "GK":
        return inspect_turn(case,key,n,t,rows)
    test = inspect_turn(case,"G01",n,t,rows)
    if case.get("mode")=="negative":
        valid = (t["status"]=="insufficient_path" and not t["citations"] and not t["paths"]
                 and test["integrity"] and not test["substantive"])
        return test | dict(need="insufficient",automation=valid,mislinked=bool(t["paths"]))
    goal = [s["unit_id"] for s in case["sources"]]
    def qualifies(p):
        if case.get("mode")=="range":
            return in_range(key,p,goal,rows,t["citations"])
        return path_ok(p,goal,rows,t["citations"])
    paths = [p for p in t["paths"] if qualifies(p)]
    graph = any(e["tool"]=="find_clause_paths" and e["backend"]=="neo4j" and e["status"]=="ok"
                and e["queries"]>=len(goal)-1 for e in t["runtime"].get("tools",[]))
    hit = bool(graph and paths and test["integrity"] and test["read"] and test["cited"])
    scoped = not case.get("qualifier") or any(
        case["qualifier"] in norm(step["qualifier"]) or
        case["qualifier"] in norm(step["spans"][0][3]) for path in paths for step in path)
    direct = hit and any(line_evidence(t,p,rows,False) for p in paths)
    linked = hit and any(line_evidence(t,p,rows) for p in paths)
    full = (hit and scoped and test["action"]=="answer" and
            not test["partial"] and not test["missing"])
    if key[0]=="G":
        check(not full or test["automation"], "Primary rubric unexpectedly relaxed")
    if case.get("mode")=="mixed":
        endpoint = case["sources"][-1]
        phrases = [norm(s) for s in endpoint["required"]]
        evidence = [norm(c["focus"]) for c in t["citations"] if c["unit_id"]==endpoint["unit_id"]]
        # Diagnostic only. A semantic judgement remains necessary for partial/paraphrased answers.
        test["endpoint_in_text"] = bool(phrases) and all(p in norm(t["answer"]) for p in phrases)
        test["endpoint_in_cites"] = bool(phrases) and all(any(p in s for s in evidence) for p in phrases)
    return test | dict(path=bool(paths),retrieved_chain=hit,graph_called=graph,automation=full,
                       visible_chain=direct,visible_refs=linked,scoped=scoped,hops=len(goal)-1)


def adjudicate(case,k,n,t,rows,note):
    result=assess(inspect(case,k,n,t,rows),t,note)
    if k[0]=="K" and not result["correct"] and result["failure"]!="技术异常":
        if case["mode"]=="negative":
            failure="错误连边" if result["mislinked"] else "未确认路径限制"
        elif result["retrieved_chain"]:
            failure="终点或限定未齐"
        else:
            failure="路径未完整返回"
        result["failure"]=failure
    return result


def score(cases,runs,rows,reviews):
    scores={}
    metrics={}
    check(reviews.keys()==runs.keys(),"Missing arm")
    for arm,groups in runs.items():
        notes=reviews[arm]
        check(set(groups)==set(notes),"Unexpected set of reviewed cases")
        results={}
        for k,turns in groups.items():
            case=cases[base_key(k)]
            results[k]=[adjudicate(case,k,n,t,rows,review) for n,(t,review) in
                        enumerate(zip(turns,notes[k],strict=True),1)]
        main = {k:v for k,v in groups.items() if not k.startswith("K")}
        metrics[arm]=aggregate({k:results[k] for k in main},main)
        scores[arm]=results
    return scores,metrics


def verdict(turn,tag,note,supports,sufficient):
    return dict(turn_sha256=fingerprint(turn),tag=tag,note=note,
                supports=supports,sufficient=sufficient)
