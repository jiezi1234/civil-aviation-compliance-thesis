"""Separate missing facts from missing proof, and both from a failed tool or source check."""
import re

from . import answer, clarification, condition_lists
from .cross_index import item_markers, normalized
from .references import result

GAPS = {
    "no_candidates": "在当前开发库的检索范围内没有找到匹配条文。不能据此认定没有相关规定。",
    "no_direct_evidence": "本轮核对的条文不能直接回答这个问题。不能据此认定没有相关规定。",
    "document_not_found": "当前开发库未定位到指定的文件或条号，无法核对原文。不能据此认定该规定不存在。",
    "version_not_found": "未匹配到这个版本。请核对年份或文号，也可以重新选择上面的版本。",
    "conflicting_identity": "文件名、文号或版本日期指向不同的记录。请核对后，重新给出要查的文件和条号。",
    "indistinguishable_sources": "收录的文件标识不足以区分来源，暂时不能选定版本。请提供准确的文号。",
    "multiple_addresses": "问题涉及多份文件、多个版本或条号。请先指定一份文件的一个版本和条号，分开核对。",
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
    if status=="conversation":
        action = "conversation"
    elif status == "clarify":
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


SERVICE_ERRORS = {
    "chat_timeout":"在线模型未在时限内完成判断。",
    "chat_circuit":"模型服务连续出现故障，本轮暂缓调用。",
    "model_budget":"本轮剩余时间不足，已停止在线调用。",
    "model_unavailable":"模型服务暂时不可用，本轮未完成判断。",
    "invalid_response":"模型返回的内容未通过格式检查，本轮未完成判断。",
    "index_unavailable":"检索服务暂时不可用，未能查证条文。",
    "index_incomplete":"部分检索服务不可用，现有结果不足以完成查证。",
    "source_unavailable":"原文读取服务暂时不可用，本轮无法核对依据。",
    "tool_error":"查证工具执行异常，已停止本轮查证。",
    "service_error":"本轮处理异常，未生成查证结果。",
    "turn_timeout":"本轮已达到处理时限，已停止等待。",
    "tool_timeout":"本轮查证工具超过时限，已停止等待。",
}


def failure(reason, candidates=None, *, tool=None):
    """An operational failure is neither a missing fact nor a finding about the corpus."""
    if reason not in SERVICE_ERRORS:
        reason = "service_error"
    out = candidates or result("unavailable","")
    text = SERVICE_ERRORS[reason]
    stages = {"search_clauses":"检索条款","lookup_entities":"定位实体",
              "find_clause_paths":"追溯图谱路径","get_clauses":"核验原文"}
    if reason=="tool_timeout" and tool in stages:
        text = stages[tool]+"超时，本轮未完成查证。"
        out["interrupted_tool"] = tool
    if out["citations"]:
        text += "下方条文已核对原文，仅供查阅，尚未确认能否回答问题。"
        out["candidate_only"] = True
    out.update(status="timeout" if reason in {"tool_timeout","turn_timeout"} else "unavailable",
               answer=text+"请稍后重试。")
    return annotate(out,reason=reason)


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
    if state=="conflicting_sources":
        from . import documents
        out = gap(state, "同一条文的两份提取文本有差异，可能涉及排版或解析。暂不自动引用，请对照原件核对。")
        match = documents.directory(base).locate(question)
        if pointers := documents.variants(base,match.variants):
            out["source_variants"] = pointers
        return out
    if state=="multiple_addresses":
        return annotate(result("clarify", GAPS[state]), reason=state)
    if state in GAPS:
        return gap(state)
    if hasattr(base,"addresses") and (pending := clarification.address(question,base)):
        return ask(pending)
    return annotate(result("clarify", "本轮不能唯一确定条文。你要先核对哪一份文件的哪一条？"),
                    reason="ambiguous_document")


def conditional_overview(question, sources, cites, pending):
    """A general request can be met by a complete list, without choosing a branch for the user."""
    scope = clarification.general_scope(question)
    if not scope or not (len(cites)==1 or pending):
        return None
    topic,terms = scope
    eligible = []
    for ref,row in sources.items():
        body = row["span"][2]
        marks = item_markers(body)
        if not 2<=len(marks)<=5:
            continue
        numbers = [normalized(m[1])[1:-1] for m in marks]
        if numbers not in [list("一二三四五"[:len(marks)]),list("12345"[:len(marks)])]:
            continue
        lead = body[:marks[0].start()].strip()
        if not (all(term in lead for term in topic) and lead.endswith(("：",":"))
                and re.search(r"(?:下列|以下|不同)(?:情形|情况|条件|规定|标准)",lead)
                and re.search(r"应当|必须|可以|不得|负责",lead)):
            continue
        ends = [m.start() for m in marks[1:]]+[len(body)]
        items = [body[m.end():end] for m,end in zip(marks,ends,strict=True)]
        if not all(all(term in item for term in terms) for item in items):
            continue
        eligible.append((ref,items))
    # Never choose among versions or turn weak keyword matches into an answer.
    if len(eligible)!=1:
        return None
    ref,items = eligible[0]
    if cites and cites[0]["ref"]!=ref:
        return None
    if pending:
        covered = [{i for i,item in enumerate(items) if opt in item} for opt in pending["options"]]
        if not all(covered) or len(set.union(*covered))<2:
            return None
    selected = {ref:sources[ref]}
    ids = list(answer.segments(selected))
    if not 1<=len(ids)<=6:
        return None
    status,full = answer.verify(dict(status="found",citations=ids),selected)
    if full[0]["focus"].strip()!=sources[ref]["span"][2].strip():
        return None
    out = annotate(result(status,answer.compose(status,full,[])) | {"citations":full})
    out["decision"]["conditional"] = True
    return out


def quoted_gap(missing, question):
    """Accept only a verbatim, bounded user subquestion. Never execute it or turn it into a fact."""
    if not isinstance(missing,str) or not 2<=len(missing)<=48:
        return False
    parts = question.split("。用户补充查询范围为")
    if (not any(missing in part for part in parts)
            or any(missing.strip("，。？！?！")==part.strip("，。？！?！") for part in parts)
            or not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9（）()、·，,. -]+[？?]?",missing)):
        return False
    if not clarification.UNSAFE.search(missing):
        return True
    # A question about an obligation may itself contain a modal verb. Keep
    # the stricter prompt/option filter everywhere else, including fragments.
    prompts = [q.strip() for q in re.split(r"[？?]",parts[0]) if q.strip()]
    piece = missing.rstrip("?？")
    return (len(prompts)>1 and piece in prompts and bool(re.search(
            r"谁|哪|几|多少|多久|何时|何种|什么|怎样|如何|怎么|是否|吗$",piece))
            and not clarification.UNSAFE.search(re.sub("必须|应当|禁止|无需","",piece)))


def assess(models, question, sources, *, development, compare_scope=False):
    """The model supplies IDs and type hints. Only the backend can authorize a follow-up."""
    if development:
        pending = clarification.event_question(question, sources)
        if pending:
            return ask(pending, "missing_event")
    if development and getattr(models, "live", False):
        status, cites, proposal = answer.select_development(models, question, sources, details=True,
                                                             compare_scope=compare_scope)
    else:
        proposal = answer.select(models, question, sources)
        status, cites = answer.verify(proposal, sources)
    if proposal.get("reason") == "conflicting_sources":
        return gap("conflicting_sources")
    pending = None
    if status in {"partial","clarify"}:
        if compare_scope and "用户补充查询范围为" not in question:
            from .condition_evidence import from_proposal
            pending = from_proposal(proposal,question,sources)
        else:
            pending = clarification.supported_question(proposal, question, sources)
    if development and status in {"source_only","clarify"}:
        overview = conditional_overview(question, sources, cites, pending)
        if overview:
            return overview
    if status == "source_only":
        if development and not compare_scope:
            cites = condition_lists.include_groups(question,sources,cites)
        return annotate(result(status, answer.compose(status, cites, [])) | {"citations":cites})
    if status == "clarify" and pending:
        return ask(pending)
    if status != "partial":
        # A bare "clarify" or an invented choice proves no resolvable ambiguity.
        return gap("no_direct_evidence")
    missing = proposal.get("unanswered")
    if not quoted_gap(missing,question):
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
