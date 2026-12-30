"""Bind a second question to the requested nodes of a verified path."""
import re

from . import decision
from .answer import OutsideScope
from .provider import ProviderError
from .cross_route import CONTENT
from .cross_scope import introduction
from .cross_reply import restrictions
from .references import result, excerpt

ALL = re.compile(r"沿途|逐条|每一?条(?:款|文)?|各(?:个节点|条款|条文)")
FIRST = re.compile(r"起点|起始条款|首条")
MIDDLE = re.compile(r"中间(?:条款|条文|节点|一条|那条)")
LAST = re.compile(r"终点|最后一条|末条")


def nodes(question, steps):
    """None means the user did not single out any position on this path."""
    route = [steps[0]["source"]]+[s["target"] for s in steps]
    if ALL.search(question):
        return set(route)
    chosen = set()
    if FIRST.search(question):
        chosen.add(route[0])
    if LAST.search(question):
        chosen.add(route[-1])
    if MIDDLE.search(question):
        if len(route)==2:
            return set()
        chosen.update(route[1:-1])
    return chosen or None


def prepare(catalog, request, out, question):
    """Constrain candidate sentences before selection. Preserve all original offsets."""
    required = nodes(question,out["paths"][0]["steps"]) if question else None
    ranges = restrictions(catalog,request,out["paths"])
    sources = {}
    for ref,row in out["sources"].items():
        uid = row["unit_id"]
        if required is not None and uid not in required:
            continue
        if uid in ranges:
            if not ranges[uid]:
                continue
            row = row | dict(selection_ranges=ranges[uid],
                             item_introduction=introduction(row["span"][2],ranges[uid]))
        sources[ref] = row
    return sources,required


def original(sources):
    """An explicit request for each article's wording cannot be met with a single terminal quote."""
    lines = ["按路径顺序列出原文，有款项限定的只列对应范围。"]
    selected = []
    for ref,row in sources.items():
        text = row["span"][2]
        if lead := row.get("item_introduction"):
            lines.append(f"[{ref}] 总起句\n{lead}")
        for a,b in row.get("selection_ranges",[(0,len(text))]):
            quote = excerpt(row,ref,a,b)
            lines.append(f'[{ref}] 《{row["title"]}》{row["label"]}\n{quote["focus"]}')
            selected.append(quote)
    return decision.annotate(result("source_only","\n".join(lines)) | {"citations":selected})


def add_introductions(finding,sources):
    """Keep the lead in the reference highlight, without making it independently selectable."""
    for c in finding["citations"]:
        row = sources[c["ref"]]
        if lead := row.get("item_introduction"):
            c["lead_start"] = row["span"][2].index(lead)
    return finding


def assess(models, catalog, request, out, question, fallback, *, development):
    sources,required = prepare(catalog,request,out,question)
    if required==set():
        return decision.gap("no_direct_evidence","这是一跳路径，没有中间条款可以核对。")
    if not sources or required and not required<={r["unit_id"] for r in sources.values()}:
        return decision.gap("no_direct_evidence","未能唯一划定所问款项的原文范围，不能据此回答。")
    if required and CONTENT.fullmatch(question):
        return add_introductions(original(sources),sources)
    if models is None:
        raise ProviderError("cache_miss")
    try:
        finding = decision.assess(models,question or fallback,sources,development=development)
    except OutsideScope:
        return decision.gap("no_direct_evidence","选出的句子超出已核对的引用范围，不能据此回答。")
    if finding["status"]=="source_only":
        add_introductions(finding,sources)
        for c in finding["citations"]:
            if lead := sources[c["ref"]].get("item_introduction"):
                finding["answer"] += f'\n[{c["ref"]}] 对应的总起句\n{lead}'
    if required and finding["status"]=="source_only":
        missing = required-{c["unit_id"] for c in finding["citations"]}
        if missing:
            refs = "、".join(f"[{k}]" for k,v in sources.items() if v["unit_id"] in missing)
            finding.update(status="partial",unanswered=question)
            finding["answer"] += f"\n{refs} 未核对到能直接回答该问题的原句，以上只覆盖部分条款。"
            decision.annotate(finding,reason="partial_evidence",partial=True)
    return finding
