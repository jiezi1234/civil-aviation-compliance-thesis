"""Separate missing facts from missing proof, and both from a failed tool or source check."""
import re

from . import answer, clarification
from .references import result

GAPS = {
    "no_candidates": "在当前开发库的检索范围内没有找到匹配条文。不能据此认定没有相关规定。",
    "no_direct_evidence": "本轮核对的条文不能直接回答这个问题。不能据此认定没有相关规定。",
    "document_not_found": "当前开发库未定位到指定的文件或条号，无法核对原文。不能据此认定该规定不存在。",
    "version_not_found": "当前开发库未能定位到所选年份的版本，不能直接改用其他版本作答。",
    "unverified_version": "仅凭开发库的版本名称无法判定现行效力或个案适用性。可以按明确的年份和条号查阅收录的原文。",
    "conflicting_sources": "本次查到的资料无法确定应采用哪项规定，暂不作出结论。需要进一步核对版本和适用范围。",
    "unresolved_scope": "目前还不能确定适用范围，不能把不同情形的规定合并成一个答案。",
    "selection_unavailable": "已查到关联路径，但选取原句的服务暂时不可用，未能核对问题的直接依据。",
}
FAILURES = {"unavailable","invalid_evidence","graph_unavailable","budget_exceeded","timeout"}


def annotate(out, *, reason=None, partial=False):
    """Stable decision metadata shared by single-turn, session history and the UI."""
    if "decision" in out and not reason:
        return out
    status = out["status"]
    if status == "clarify":
        action = "clarify"
        if not reason:
            if out.get("missing"):
                reason = "missing_fact"
            elif out.get("conflicts"):
                reason = "conflicting_facts"
            elif out.get("choices"):
                reason = "choose_reference"
            else:
                reason = "unclear_request"
    elif status in ("empty", "partial", "insufficient_path"):
        action = "insufficient_evidence"
        reason = reason or ("no_candidates" if status == "empty" else status)
    elif status == "source_only":
        action = "answer"
        reason = reason or "verified_source"
    elif status in FAILURES:
        action = "error"
    else:
        action = "outside" if status == "outside" else "scope"
    out["decision"] = dict(action=action, reason=reason or status, partial=partial or status=="partial")
    return out


def gap(reason, message=None):
    return annotate(result("empty", message or GAPS[reason]), reason=reason)


def ask(prompt, reason=None):
    if not reason:
        reason = {"purpose":"ambiguous_goal","document":"ambiguous_document",
                  "version":"ambiguous_version"}.get(prompt["slot"],"missing_scope")
    return annotate(result("clarify", prompt["question"], clarification=prompt), reason=reason)


def address_issue(base, question, state):
    if state == "empty":
        return gap("document_not_found")
    if hasattr(base,"addresses"):
        pending = clarification.address(question, base)
        if pending:
            if pending["slot"]=="version" and clarification.CURRENT.search(question):
                return gap("unverified_version")
            return ask(pending)
        if len(re.findall(clarification.LABEL, question)) == 1 and len(clarification.NAMES.findall(question)) <= 1:
            return gap("conflicting_sources")
    return annotate(result("clarify", "本轮不能唯一确定条文。你要先核对哪一份文件的哪一条？"),
                    reason="ambiguous_document")


def assess(models, question, sources, *, development):
    """The model supplies IDs and type hints. Only the backend can authorize a follow-up."""
    if development:
        pending = clarification.event_question(question, sources)
        if pending:
            return ask(pending, "missing_event")
    if development and getattr(models, "live", False):
        status, cites, proposal = answer.select_development(models, question, sources, details=True)
    else:
        proposal = answer.select(models, question, sources)
        status, cites = answer.verify(proposal, sources)
    if proposal.get("reason") == "conflicting_sources":
        return gap("conflicting_sources")
    if status == "source_only":
        return annotate(result(status, answer.compose(status, cites, [])) | {"citations":cites})
    pending = (clarification.supported_question(proposal, question, sources)
               if status in {"partial","clarify"} else None)
    if status == "clarify" and pending:
        return ask(pending)
    if status != "partial":
        # A bare "clarify" or an invented choice proves no resolvable ambiguity.
        return gap("no_direct_evidence")
    missing = proposal.get("unanswered")
    parts = question.split("。用户补充查询范围为")
    if not (isinstance(missing,str) and 2 <= len(missing) <= 48 and any(missing in part for part in parts)
            and all(missing.strip("，。？！?！") != part.strip("，。？！?！") for part in parts)
            and not clarification.UNSAFE.search(missing)
            and re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9（）()、·，,. -]+[？?]?", missing)):
        # Without a verifiable boundary, do not imply the whole question was answered.
        return gap("no_direct_evidence")
    text = "下列原文只能回答其中一部分。\n" + "\n".join(f'[{c["ref"]}] {c["focus"]}' for c in cites)
    if pending:
        out = ask(pending)
        out["decision"]["partial"] = True
        text += f"\n关于“{missing}”，" + pending["question"]
    else:
        out = annotate(result("partial",""),reason="partial_evidence")
        text += f"\n关于“{missing}”，本次未查到直接依据。"
    return out | dict(answer=text, citations=cites, unanswered=missing)
