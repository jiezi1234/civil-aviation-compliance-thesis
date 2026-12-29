"""Local reading within a previously cited clause. No generated answer or guessed subject."""
import re
from . import answer, decision, references

# Prefer direct language from the follow-up, then the already cited sentence for a bare facet.
FACETS = (
    (r"多久|何时|什么时候|几次|多长|多少次|时限|频率|多长时间",
     r"[一二三四五六七八九十百两半0-9]+(?:个)?(?:小时|日|年|月|天|次|分钟)|每年|立即|及时"),
    (r"谁|主体|哪些单位", r"应当|负责|可以|不得|组织|主管|由"),
    (r"例外|除外", r"除外|另有规定|不适用|但是|除非"),
    (r"条件|什么情况|前提", r"除|如果|对于|情形|前提|符合|发生|的，|时，"),
    (r"其他方式|其他办法|别的办法|备选|还有什么方式", r"或者|也可以|其他"),
)
STOP = re.compile(r"请问|刚才|刚刚|这条|这个|这项|原文|条款|规定|具体|可以|能否|是否|什么|还有|哪些|如何|需要|负责|应当|要求|前面|上面|该条")


def query(sources, handle, question):
    row = references.read(sources, handle)
    ref = handle["ref"]
    title = f'《{row["title"]}》{row["label"]}'
    text = row["span"][2]
    question = references.REFERENCE.sub("", question)
    clean = STOP.sub(" ", question.replace(title, ""))
    pairs = {s[i:i+2] for s in re.findall(r"[\u4e00-\u9fff]+", clean)
             for i in range(len(s)-1)}
    facets = [pattern for ask,pattern in FACETS if re.search(ask,question)]
    ranked = []
    for sid, (_, start, end) in answer.segments({ref:row}).items():
        sentence = text[start:end]
        matched = sum(part in sentence for part in pairs)
        nearby = (start < handle["end"] and end > handle["start"])
        hits = sum(bool(re.search(p, sentence)) for p in facets)
        if hits < len(facets) or (not facets and not matched):
            continue
        ranked.append(((matched, nearby), sid))
    if not ranked:
        return decision.gap("no_direct_evidence", f"只核对了 {title}，没有找到能直接回答追问的原句。"
                            "这不能说明其他条文也没有规定。可以查阅该条全文，或用新话题检索整个开发库。")
    best = max(rank for rank,_ in ranked)
    selected = [sid for rank,sid in ranked if rank == best]
    if len(selected) > 6:
        return references.result("clarify", "同一条中有多处可能相关，请明确要核对的动作或主体。")
    status, citations = answer.verify({"status":"found","citations":selected}, {ref:row})
    citations[0]["origin"] = "context"
    data = references.result(status, "仅在上次引用的条款内定位到以下原文，请核对上下文。")
    data.update(citations=citations, sources={ref:row}, scope=title, model_mode="local")
    return data
