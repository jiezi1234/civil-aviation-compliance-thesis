"""Paired outcome tables, failure localization and descriptive sensitivity checks."""
from collections import Counter, defaultdict
from math import comb
from statistics import mean, median
import re
import unicodedata

from .metrics import ratio
from .paired_protocol import COMMITS
from .protocol import check


def primary_family(c):
    """Same normalization as caac_holdout.family, without loading the development database."""
    title = c["sources"][0]["title"] if c["sources"] else c["document"]
    inside = re.findall(r"《([^》]+)》",title)
    name = inside[0] if len(inside)==1 else title
    return re.sub(r"[\W_]+","",unicodedata.normalize("NFKC",
                  re.sub(r"[（(].*?[)）]|中华人民共和国|\d{4}年.*版","",name)))


def exact(wins,losses):
    n=wins+losses
    return min(1., 2*sum(comb(n,i) for i in range(min(wins,losses)+1))/2**n)


def pass_all(group):
    return all(t["correct"] for t in group)


def contrast(keys,pair,cases):
    check(len(set(keys))==len(keys) and bool(keys),"Missing or repeated comparison units")
    cells={s:[] for s in ("both","gain","loss","neither")}
    by_title=defaultdict(list)
    for k in sorted(keys):
        a,b=pair(k)
        cells["both" if a and b else "gain" if b else "loss" if a else "neither"].append(k)
        by_title[primary_family(cases[k])].append(int(b)-int(a))
    won,lost=len(cells["gain"]),len(cells["loss"])
    grouped=[mean(ds) for ds in by_title.values()]
    positive,negative=sum(s>0 for s in grouped),sum(s<0 for s in grouped)
    return dict(n=len(keys),cells=cells,baseline=len(cells["both"])+lost,current=len(cells["both"])+won,
                delta_pp=round((won-lost)*100/len(keys),2),p_exact=round(exact(won,lost),7),
                family=dict(n=len(grouped),gain=positive,loss=negative,tie=len(grouped)-positive-negative,
                            equal_weight_pp=round(100*mean(grouped),2),
                            p_sign=round(exact(positive,negative),7)))


def location(k,idx,j,t,graph):
    """Only use observable symptoms. Do not equate a tool fallback with an unsuccessful response."""
    if j["correct"]:
        return "通过"
    if not j["integrity"]:
        return "引文核验失败"
    if j["action"]=="error":
        return "服务或工具中断"
    if j["need"]=="clarify":
        return {"clarify":"追问偏题","answer":"缺条件先给条文"}.get(j["action"],"缺条件未追问")
    if k[0] in "CD" and idx==1 and t["action"]=="new":
        return "补充被当成新题"
    if k=="K03":
        return "预设路径跨款，需复核"
    if k[0] in "GK" and k in graph:
        if not j["graph_called"] and j["action"]=="clarify":
            return "查图前被拦截"
        if not graph[k]["complete"]:
            return "图中缺所需关系"
        if not j["retrieved_chain"]:
            return "有边但未返回完整路径"
        return "路径或终点回答不全"
    if j["need"]=="insufficient":
        return "未正确说明缺口"
    if j["action"]=="clarify":
        return "额外追问"
    if j["failure"]=="严格要点未齐":
        return j["failure"]
    if j["need"]=="original" and j["cited"]:
        return "指定原文截断"
    if j["read"]:
        if not j["substantive"]:
            return "已读到但未回答"
        if not j["cited"]:
            return "已读到但引错条文"
        return "选句或答案覆盖不全"
    if j["ranks"]["hits"]["full5"]:
        return "前五找齐但未读齐"
    if j["ranks"]["hits"]["full20"]:
        return "排在前五以后且未读齐"
    if not t["retrieval"].get("hits"):
        return "检索未返回候选"
    return "前二十未找齐"


def context(main,runs,scores):
    def selection(group):
        keys=[k for k in main if k[0]==group]
        true=[k for k in keys if scores[k][0]["correct"]]
        missing=[k for k in keys if not scores[k][0]["correct"]]
        new=[k for k in keys if runs[k][1]["action"]=="new"]
        return dict(first=ratio(scores[k][0]["correct"] for k in keys),
                    second=ratio(scores[k][1]["correct"] for k in keys),
                    both=ratio(pass_all(scores[k]) for k in keys),
                    after_valid=ratio(scores[k][1]["correct"] for k in true),
                    recovered=sorted(k for k in missing if scores[k][1]["correct"]),
                    new_topic=sorted(new),new_after_valid=sorted(set(new)&set(true)),
                    second_actions=dict(Counter(runs[k][1]["action"] for k in keys)),
                    single=ratio(pass_all(scores["S"+k[1:]]) for k in keys) if group=="C" else None)
    return {g:selection(g) for g in "CD"}


def service(main,run,results):
    flat=[(k+f"/{i+1}",t,j) for k in main for i,(t,j) in enumerate(zip(run[k],results[k],strict=True))]
    api_fault=[k for k,t,j in flat if j["action"]=="error"]
    failed=[k for k,t,j in flat if t["runtime"].get("inference",{}).get("failed",0)]
    tools=[tool for _,t,_ in flat for tool in t["runtime"].get("tools",[])]
    status=Counter(s["status"] for s in tools)
    phase=Counter()
    for _,t,_ in flat:
        for step in t["runtime"].get("inference",{}).get("steps",[]):
            phase[step["stage"]+"/"+step["status"]]+=1
    return dict(errors=api_fault,turns_with_model_failures=failed,
                recovered_with_success=[k for k,t,j in flat if k in failed and j["correct"]],
                stage_status=dict(phase),tool_status=dict(status),
                above_10s=[k for k,t,j in flat if t["ms"]>10000],
                above_35s=[k for k,t,j in flat if t["ms"]>35000],
                maximum_ms=round(max(t["ms"] for _,t,_ in flat),2))


def graph_overview(cases,scores,structure):
    pos={k:r[0] for k,r in scores.items() if k in structure}
    def measure(keys):
        return dict(edges=ratio(e for k in keys for e in structure[k]["edges"]),
                    complete_in_graph=ratio(structure[k]["complete"] for k in keys),
                    returned=ratio(pos[k]["retrieved_chain"] for k in keys),
                    printed=ratio(pos[k]["visible_chain"] for k in keys),
                    printed_with_refs=ratio(pos[k]["visible_refs"] for k in keys),
                    passed=ratio(pos[k]["correct"] for k in keys))
    primary=[k for k in pos if k.startswith("G")]
    stress=[k for k in pos if k.startswith("K")]
    negative=sorted(k for k,c in cases.items() if c.get("mode")=="negative")
    mixed = sorted(k for k in stress if cases[k]["mode"]=="mixed")
    return dict(main=measure(primary),stress=measure(stress),all_positive=measure(primary+stress),
                endpoint_in_text=ratio(pos[k]["endpoint_in_text"] for k in mixed),
                endpoint_in_cites=ratio(pos[k]["endpoint_in_cites"] for k in mixed),
                by_task={m:measure([k for k in stress if cases[k]["mode"]==m])
                         for m in ("three","chain","range","mixed")},
                false_links=ratio(scores[k][0]["mislinked"] for k in negative),
                rejected=ratio(scores[k][0]["correct"] for k in negative))


def paired(cases, runs, scores, structure, isolation):
    main=[k for k in cases if k[0]!="K"]
    stress=[k for k in cases if k[0]=="K"]
    check((len(main),len(stress))==(120,16),"Unexpected denominators")
    def measure(keys,fn=pass_all):
        return contrast(keys,lambda k: tuple(fn(scores[a][k]) for a in COMMITS),cases)
    by_title={tier:measure([k for k in main if isolation["tiers"][k]==tier])
              for tier in ("family","article","address")}
    joined=dict(main=measure(main),stress=measure(stress),novelty=by_title,
                by_group={g:measure([k for k in main if k[0]==g]) for g in "NMAGPUDC"},
                direct=measure([k for k in main if k[0] in "NM"]),
                followup=measure([k for k in main if k[0]=="C"],lambda a:a[1]["correct"]),
                clarification=measure([k for k in main if k[0] in "CD"],lambda a:a[0]["correct"]))
    # Post hoc sensitivity only. Preserve the original article-level task, denominator and grades.
    joined["stress_without_disputed"] = measure([k for k in stress if k!="K03"])
    arms={}
    for a in COMMITS:
        g=structure[a]
        first=defaultdict(list)
        for k,v in scores[a].items():
            for i,(j,t) in enumerate(zip(v,runs[a][k],strict=True)):
                j["symptom"]=location(k,i,j,t,g)
            if k in main and not pass_all(v):
                first[next(j["symptom"] for j in v if not j["correct"])].append(k)
        arms[a]=dict(first={k:sorted(v) for k,v in first.items()},
                     context=context(main,runs[a],scores[a]),
                     service=service(main,runs[a],scores[a]),
                     graph=graph_overview(cases,scores[a],g))
    diff=[t["ms"]-u["ms"] for k in main for t,u in zip(runs["after"][k],runs["before"][k],strict=True)]
    joined["matched_turn_latency"]=dict(median_change_ms=round(median(diff),2),
                                        faster=ratio(v<0 for v in diff))
    return dict(compare=joined,details=arms)
