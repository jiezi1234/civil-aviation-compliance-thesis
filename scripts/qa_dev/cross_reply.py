"""Materialize a selected Neo4j path with verified spans at both ends and any support."""
from time import monotonic

import caac_source_graph as sg
from .answer import FACT_NAMES
from .cross_store import Offline, LimitReached
from .cross_search import locate, readings, scope_range, signature, title
from .cross_index import allows_next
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
    for i,link in enumerate(chain):
        sg.ensure(catalog.links.get(link.key)==link, "Unknown link")
        if i:
            sg.ensure(allows_next(chain[i-1],catalog.rows[link.src],link.evidence[0]["span"][0]),
                      "Traversal outside a cited item")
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


def materialize(chains, fetched, plan, offset):
    """Bind every displayed path to a common, immutable set of E numbers."""
    refs = {uid:f"E{i}" for i,uid in enumerate(plan.units,1)}
    sources = {ref:fetched[uid] for uid,ref in refs.items()}
    main = {uid for chain in chains for e in chain for uid in (e.src,e.dst)}
    ends = {chain[-1].dst for chain in chains
            if chain[-1].kind=="REFERS_TO" and not chain[-1].qualifier}
    citations = []
    for uid,ref in refs.items():
        spans = [p["span"] for chain in chains for link in chain
                 for p in link.evidence if p["unit_id"]==uid]
        a,b = min(s[0] for s in spans), max(s[1] for s in spans)
        row = fetched[uid]
        if uid in ends and len(row["span"][2])<=520:
            a,b = 0,len(row["span"][2])
        citations.append(excerpt(row,ref,a,b,origin="cross" if uid in main else "support"))
    paths = []
    for option,chain in zip(plan.choices,chains,strict=True):
        steps = []
        for n,link in enumerate(chain,1):
            evidence = [dict(p,ref=refs[p["unit_id"]],evidence_id=f"{link.key}:{i}")
                        for i,p in enumerate(link.evidence,1)]
            steps.append(dict(step_no=n,source=link.src,target=link.dst,relation=link.kind,
                              rule=link.rule,assertion=link.key,reason=link.reason,conditions=dict(link.requires),
                              qualifier=link.qualifier,evidence=evidence,
                              evidence_ids=[p["evidence_id"] for p in evidence]))
        paths.append(dict(source="neo4j_cross",review="pending",option=option+offset,
                          unit_id=chain[0].src,steps=steps))
    return dict(citations=citations,sources=sources,paths=paths,model_mode="local",route="cross")


def describe_path(chain, fetched, refs, start_suffix):
    """Include every intermediate article, instrument change and explicit restriction."""
    first = fetched[chain[0].src]
    version = first["doc_version_id"]
    names = [title(first)+start_suffix+" ["+refs[chain[0].src]+"]"]
    for edge in chain:
        row = fetched[edge.dst]
        name = row["label"] if row["doc_version_id"]==version else title(row)
        names.append(name+"".join(edge.qualifier.split())+" ["+refs[edge.dst]+"]")
        version = row["doc_version_id"]
    return " → ".join(names)


def explain(catalog, search, request, plan, chains, fetched):
    refs = {uid:f"E{i}" for i,uid in enumerate(plan.units,1)}
    _,suffix = locate(catalog,request.start)
    distinct = search.distinct
    covered = len(plan.choices)
    next_offset = request.offset+covered if request.list_all and request.offset+covered<distinct else None
    full = next_offset is None
    explicit = all(e.kind=="REFERS_TO" for c in chains for e in c)
    lines = []
    if search.total>1:
        prefix = f"查到 {distinct} 条路径"
        if search.total>distinct:
            prefix += f"（{search.total} 组引用位置）"
        if request.offset and request.list_all:
            prefix += f"，本组核对第 {request.offset+1} 至 {request.offset+covered} 条"
        elif request.list_all:
            prefix += f"，已核对 {covered} 条"
        else:
            unit = "组" if search.total>distinct else "条"
            prefix += f"，当前选中第 {request.option+request.offset} {unit}"
        lines.append(prefix+"。")
    descriptions = []
    for option,chain in zip(plan.choices,chains,strict=True):
        label = "明文引用" if all(e.kind=="REFERS_TO" for e in chain) else "待复核业务关联"
        name = f"路径 {option+request.offset} · " if covered>1 else ""
        detail = describe_path(chain,fetched,refs,suffix)
        descriptions.append(detail)
        if covered>1 and len(descriptions)>1:
            # Every branch has the same verified origin. Keep the article and
            # evidence handle visible, and print its long title only once.
            detail = detail.removeprefix("《"+fetched[chain[0].src]["title"]+"》")
        lines.append(f"{name}{len(chain)} 跳{label}　{detail}")
    if not full:
        lines.append(f"还有 {distinct-next_offset} 条未展示。选择“下一组路径”可继续核对。")
    if explicit:
        lines.append("引用只说明原文指向，不能据此认定终点规定适用。")
    else:
        lines.append("业务关联仍待复核，请逐跳核对条件和原文。")
    limited = any(e.qualifier and len(e.evidence)==2 for c in chains for e in c)
    if limited:
        lines.append("部分款项仅核实到引用文字，未能唯一划定被引范围，已停止从该处延伸。")
    elif suffix or any(e.qualifier for c in chains for e in c):
        lines.append("请按标出的款项范围阅读。")
    if any(fetched[uid].get("flags") for uid in plan.units):
        lines.append("部分条文带有解析复核标记。")
    coverage = dict(requested_all=request.list_all,distinct=distinct,occurrences=search.total,
                    verified=covered,options=plan.choices,complete=full,unresolved_scope=limited,
                    offset=request.offset,next_offset=next_offset,chains=descriptions)
    return "\n".join(lines),coverage


def restrictions(catalog, request, paths):
    """The same bounds apply to raw excerpts and to any model-selected sentences."""
    restricted = {}
    if request:
        start,part = locate(catalog,request.start)
        if part:
            restricted[start[0]] = [scope_range(catalog,start[0],part)]
        if request.end:
            end,part = locate(catalog,request.end)
            if part:
                restricted[end[0]] = [scope_range(catalog,end[0],part)]
    for path in paths:
        for step in path["steps"]:
            if not step["qualifier"]:
                continue
            uid = step["target"]
            spans = [tuple(p["span"][:2]) for p in step["evidence"]
                     if p["unit_id"]==uid and p["role"]=="被引项"]
            if uid in restricted:
                spans = [pair for pair in spans if pair in restricted[uid]]
            restricted[uid] = spans
    return restricted


def within_scope(catalog, request, paths, citations):
    restricted = restrictions(catalog,request,paths)
    return all(c["unit_id"] not in restricted or any(
        a<=c["start"]<c["end"]<=b for a,b in restricted[c["unit_id"]]) for c in citations)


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
    plan = readings(search,request,max_evidence)
    choices = []
    for i,chain in enumerate(search.routes,1):
        if not supplied or i in plan.choices:
            if supplied:
                sg.ensure(all(p["unit_id"] in fetched for e in chain for p in e.evidence),
                          "Selected path has unread support")
            verify(catalog,chain,fetched)
        # Unselected alternatives display only graph-verified labels and pointers.
        labels = catalog.rows if supplied else fetched
        path_names = [title(labels[chain[0].src])]+[title(labels[e.dst])+e.qualifier for e in chain]
        choices.append(dict(option=i+request.offset,labels=path_names,relations=[e.kind for e in chain],
                            positions=[e.evidence[0]["span"][0] for e in chain],
                            quotes=[e.evidence[0]["span"][2] for e in chain]))
    chains = [search.routes[i-1] for i in plan.choices]
    assembled = materialize(chains,fetched,plan,request.offset)
    text,coverage = explain(catalog,search,request,plan,chains,fetched)
    info["search"]["elapsed_ms"] = round((monotonic()-started)*1000,2)
    status = "source_only" if coverage["complete"] else "partial"
    return result(status,text,alternatives=choices,path_keys=signature(chains[0]),
                  coverage=coverage) | assembled | info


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
