"""When replay has no model result, offer local text matches for the user to inspect."""
import re

from . import answer, clarification, decision, docnames, references


# Match the whole residual request. "原文有没有金额" is not a request for a verbatim dump.
VERBATIM = re.compile(
    r"(?:我(?:得|想|需要|要)?|核(?:对)?一下|核对|麻烦|一下|能|可以|请|就|查|给我|帮我|把|的|是|看|调出|提供|复制|贴出?|列出?|给出?|[,?])*+"
    r"(?:怎么写的[?，,]?(?:给我?)?)?(?:完整|全部|整条|整段)?(?:表述|正文|条文|条款|原文|全文|内容|整条)(?:的文字)?"
    r"(?:怎么写的|是什么|可以|复制|发|给我|吗|呢|吧|[?,]|先别解读|不用解读|不要解释)*"
)


# A dated autobiographical preface can precede an explicit text lookup. Do
# not discard additional questions or turn the user's date into an edition.
EXPERIENCE = re.compile(
    r"^(?:我(?:们)?|本人)(?:曾经|曾)?(?:于|在)(?:19|20)\d{2}年(?:\d{1,2}月(?:\d{1,2}日)?)?"
    r"(?:参加(?:了|过)?(?:考试|考核|培训)|报(?:了|过)?名|提交(?:了|过)?申请)[,。]"
    r"(?=(?:请|帮我|麻烦|我想|我)?(?:查|看|核对|给我|提供|贴出))"
)


def original_request(question, base=None):
    """A unique address permits a local full-text read, never a substantive conclusion."""
    q = clarification.marked_address(question,base)
    if not re.search(clarification.LABEL,q):
        return False
    if len(clarification.NAMES.findall(q)) == 1:
        q = EXPERIENCE.sub("", q, count=1)
    rest = docnames.bare_request(q)
    return not rest or references.looks_like_source(rest) or bool(VERBATIM.fullmatch(rest))


def _terms(text):
    text = re.sub(r"《[^》]*》|" + references.LABEL, " ", text)
    text = re.sub(r"可以|多少|是否|不得|如何|应该|规定|应当|请问|有关|需要|哪些|什么|能否|负责|单位|情况|民航|人员", " ", text)
    return set(s[i:i+2] for s in re.findall(r"[\u4e00-\u9fff]+", text)
               for i in range(len(s)-1))


def candidates(base,question,publication=None):
    named, state = answer.anchor(question, base,publication)
    if state:
        return [],False,state
    exact = bool(named and re.search(clarification.LABEL, clarification.normalized(question)))
    terms = _terms(question)
    candidates = []
    for uid in named or base.rows:
        row = base.rows[uid]
        matches = {t for t in terms if t in row["body_text"]}
        if exact or (not terms and named) or (len(matches)>=3 and len(matches)*3>=len(terms)):
            candidates.append((-len(matches),uid))
    return [uid for _,uid in sorted(candidates)[:3]],exact,None


def lookup(base, question, *, selected=None, publication=None):
    if selected is not None and hasattr(base,"match_address"):
        # The checked FTS5 hits are authoritative here. Do not search a second,
        # smaller set or replace them with unverified substring matches.
        named,state = answer.anchor(question,base,publication)
        exact = bool(named and len(named)==1 and set(named)==set(selected) and original_request(question,base))
        candidates_list = list(selected)
    else:
        candidates_list,exact,state = candidates(base,question,publication)
    if state:
        return decision.address_issue(base,question,state) | {"model_mode":"local"}
    terms = _terms(question)
    if not candidates_list:
        return references.result("empty", "开发样本中没有找到匹配度足够的原文。"
                                 "可以补充文件名、中文条号或动作关键词。", model_mode="local")
    status = "source_only" if exact else "clarify"
    out = references.result(status, "已按指定条号定位到原文。" if exact else
                            "本地按关键词找到以下候选条款。请选择一条继续核对，尚未判断是否适用。",
                            sources={}, model_mode="local", route="local_lookup")
    for i,uid in enumerate(candidates_list if selected is None else list(selected),1):
        ref = f"E{i}"
        row = out["sources"][ref] = base.clause(uid) if selected is None else selected[uid]
        c = references.excerpt(row, ref, origin="local_lookup")
        if not exact and terms:
            matches = list(answer.segments({ref:row}).values())
            if matches:
                _,a,b = max(matches, key=lambda v:sum(t in c["text"][v[1]:v[2]] for t in terms))
                c = references.excerpt(row, ref, a, b, origin="local_lookup")
        out["citations"].append(c)
    if not exact:
        out["choices"] = [{k:c[k] for k in ("ref","title","label")} for c in out["citations"]]
        if hasattr(base,"match_address"):
            # Lexical candidates are browsable, not evidence that a user fact is missing.
            out["status"] = "empty"
            out["answer"] = ("本轮仅使用本地关键词检索，未核实哪些原句能直接回答问题。"
                             "下方是可供核对的候选条文，点击编号可以查看原文。")
            decision.annotate(out,reason="keyword_only")
    return out
