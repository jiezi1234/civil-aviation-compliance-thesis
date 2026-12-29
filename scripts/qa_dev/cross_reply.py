"""Materialize a selected Neo4j path with verified spans at both ends and any support."""
from time import monotonic

import caac_source_graph as sg
from .answer import FACT_NAMES
from .cross_store import Offline, LimitReached
from .cross_search import signature, title
from .references import excerpt, result


def error(status):
    messages = {
        "graph_unavailable":"当前无法读取 Neo4j，已停止跨条追溯。",
        "timeout":"图查询超过时限。请减少跳数或缩小范围。",
        "budget_exceeded":"超过本轮的扩展或原文数量上限，未返回不完整的链。请缩小查询范围。",
        "invalid_evidence":"图关系、原文位置或文件版本核验失败，已停止追溯。",
        "insufficient_path":"在指定起点、跳数、关系及终点限制下，没有找到完整路径。",
        "empty":"未在开发范围内定位到起点或终点，请核对文件全名和条号。",
        "scope_mismatch":"已知条件不支持这条路径，不能沿用原结论。",
        "unsupported_scope":"无法唯一定位指定的款项。请指定一条原文或单个编号项。",
        "option_unavailable":"该候选路径已不可选，请重新查询。",
        "clarify":"请指定文件全名和条号，或补充路径所需条件。",
    }
    return result(status,messages[status],model_mode="local",route="cross")


def verify(catalog, chain, fetched):
    """Use the original file again, never accept a quoted string from the graph as truth."""
    previous = chain[0].src
    visited = {previous}
    for link in chain:
        sg.ensure(link.src==previous and link.dst not in visited,"Broken or cyclic chain")
        sg.ensure([p["unit_id"] for p in link.evidence[:2]]==[link.src,link.dst],
                  "Missing endpoint anchors")
        for item in link.evidence:
            uid = item["unit_id"]
            if uid not in fetched:
                fetched[uid] = catalog.clause(uid)
            row = fetched[uid]
            sg.ensure((row["unit_id"],row["doc_version_id"],row["body_sha256"],row["file_sha256"]) ==
                      (uid,item["version"],item["body_sha256"],item["file_sha256"]), "Wrong support")
            sg.span(row["span"][2],*item["span"])
        visited.add(link.dst)
        previous = link.dst


def materialize(chain, fetched, max_evidence):
    order = [chain[0].src]+[link.dst for link in chain]
    supporting = [item["unit_id"] for link in chain for item in link.evidence]
    ids = list(dict.fromkeys(order+supporting))
    if len(ids)>max_evidence:
        raise LimitReached
    refs = {uid:f"E{i}" for i,uid in enumerate(ids,1)}
    sources = {ref:fetched[uid] for uid,ref in refs.items()}
    citations = []
    for uid,ref in refs.items():
        spans = [p["span"] for link in chain for p in link.evidence if p["unit_id"]==uid]
        a,b = min(s[0] for s in spans), max(s[1] for s in spans)
        row = fetched[uid]
        if uid == order[-1] and chain[-1].kind == "REFERS_TO" and not chain[-1].qualifier:
            # The final clause may be long. Expand the complete text on demand.
            if len(row["span"][2])<=520:
                a,b = 0,len(row["span"][2])
        citations.append(excerpt(row,ref,a,b,origin="cross" if uid in order else "support"))
    steps = []
    for n,link in enumerate(chain,1):
        evidence = [dict(p,ref=refs[p["unit_id"]],evidence_id=f"{link.key}:{i}")
                    for i,p in enumerate(link.evidence,1)]
        steps.append(dict(step_no=n,source=link.src,target=link.dst,relation=link.kind,
                          rule=link.rule,assertion=link.key,reason=link.reason,conditions=dict(link.requires),
                          qualifier=link.qualifier,evidence=evidence,
                          evidence_ids=[p["evidence_id"] for p in evidence]))
    trace = dict(source="neo4j_cross",review="pending",unit_id=order[0],steps=steps)
    return dict(citations=citations,sources=sources,paths=[trace],model_mode="local",route="cross")


def present(catalog,search,request,max_evidence,started,*,fetched=None):
    """Present an existing search. The agent supplies only sources read by get_clauses."""
    info = dict(link_release=catalog.release, search=search.metrics())
    if search.status!="source_only":
        data = error(search.status)
        if search.ambiguous:
            data["answer"] = search.ambiguous+"存在多个同号条款，请指定完整文件名与条号。"
        elif search.status=="clarify" and search.missing:
            data["missing"] = sorted(search.missing)
            data["answer"] = "请先确认"+"、".join(FACT_NAMES[k] for k in data["missing"])+"。"
        elif search.status=="insufficient_path" and search.reached:
            data["answer"] += f"本次实际可达 {search.reached} 跳。"
        return data | info
    supplied = fetched is not None
    fetched = {} if not supplied else fetched
    choices = []
    for i,chain in enumerate(search.routes,1):
        if not supplied or i==request.option:
            if supplied:
                sg.ensure(all(p["unit_id"] in fetched for e in chain for p in e.evidence),
                          "Selected path has unread support")
            verify(catalog,chain,fetched)
        # Unselected alternatives display only graph-verified labels and pointers.
        labels = catalog.rows if supplied else fetched
        path_names = [title(labels[chain[0].src])]+[title(labels[e.dst]) for e in chain]
        choices.append(dict(option=i,labels=path_names,relations=[e.kind for e in chain],
                            positions=[e.evidence[0]["span"][0] for e in chain],
                            quotes=[e.evidence[0]["span"][2] for e in chain]))
    chain = search.routes[request.option-1]
    assembled = materialize(chain,fetched,max_evidence)
    explicit = all(e.kind=="REFERS_TO" for e in chain)
    label = "明文引用" if explicit else "待复核业务关联"
    last = fetched[chain[-1].dst]
    shown = f"列出前 {len(choices)} 条，" if search.total>len(choices) else ""
    choice = f"找到 {search.total} 条路径，{shown}当前为第 {request.option} 条。" if search.total>1 else ""
    scope = "".join(chain[-1].qualifier.split())
    text = choice + f"沿 {len(chain)} 跳{label}到达{title(last)}{scope}。"
    if explicit:
        text += "引用仅表明条文间的指向，终点规定是否适用仍需核对。"
    else:
        text += "关联由事件、材料或系统名称匹配得到，请逐跳核对条件和原文。"
    if any(e.qualifier for e in chain):
        text += "含款项限定，请按原文限定范围阅读。"
    if any(row.get("flags") for row in assembled["sources"].values()):
        text += "部分条文带有解析复核标记。"
    info["search"]["elapsed_ms"] = round((monotonic()-started)*1000,2)
    return result("source_only",text,alternatives=choices,path_keys=signature(chain)) | assembled | info


def query(explorer, request, *, prefix=(), max_evidence=5):
    started = monotonic()
    try:
        catalog = explorer.catalog
        search = explorer.search(request,prefix=prefix)
        return present(catalog,search,request,max_evidence,started)
    except Offline:
        return error("graph_unavailable")
    except TimeoutError:
        return error("timeout")
    except LimitReached:
        return error("budget_exceeded")
    except (sg.Invalid,OSError,KeyError):
        return error("invalid_evidence")
