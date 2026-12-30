"""Dialogue policy. Context contains user facts and validated citation handles only."""
from caac_source_graph import Invalid
from . import clarification, conversation, decision, facts, measurements, references, reports, scope
from .answer import FACT_NAMES, MESSAGES
from .flow import Question, run_scoped
from .routing import NEW, decide
from . import cross_route, docnames


def _point(sources, previous, turn, plan,agent):
    if previous.get("gap_reason") and not previous.get("refs"):
        return previous, decision.gap(previous["gap_reason"], "上一轮没有可直接引用的条文，当前没有原文可以回查。"
                                      "可以补充事件细节重新检索，也可以在历史消息中查看当时的依据。")
    handle, problem = references.choose(previous, turn)
    current = dict(previous)
    if problem:
        if problem.get("choices") and plan.kind == "followup" and not turn.ref:
            current["waiting_question"] = plan.message
        return current, problem
    pending = current.pop("waiting_question", None)
    current["focus"] = handle["ref"]
    choice = plan.message.strip("。？!！? ")
    selection_only = (references.REFERENCE.fullmatch(choice) or
                      references.ORDINAL.fullmatch(choice.removeprefix("选").removesuffix("吧")))
    if previous.get("retry_query") or plan.kind == "source" and not (selection_only and pending):
        # Reading an outage candidate is allowed. It cannot become a selected
        # answer merely by asking a follow-up about its E-number.
        out = agent(Question(question="查原文"),kind="source",handle=handle)
        if previous.get("retry_query") and out["citations"]:
            out["candidate_only"] = True
            out["answer"] = "这是待核对的候选原文，尚未确认能否回答原问题。"
        return (_forget_links(current) if out["status"]=="invalid_evidence" else current),out
    question = pending if selection_only and pending else plan.message
    out = agent(Question(question=question if len(question)>1 else question+"？"),kind="followup",handle=handle)
    if out["status"]=="invalid_evidence":
        return _forget_links(current),out
    if out["citations"]:
        new_handle, = references.handles(sources, out["citations"])
        current["refs"] = [new_handle if h["ref"] == new_handle["ref"] else h
                           for h in current["refs"]]
    return current, out


def _answer(sources, previous, turn, plan, run,agent):
    if plan.kind in {"source","followup"}:
        return _point(sources, previous, turn, plan,agent)
    if plan.kind == "clarify_criteria":
        return previous, references.result("clarify", "当前路径需要已核实的事件条件，不能代为认定。"
                                            "如需查认定依据，请指定文件或条款。原条件未更改。")
    if plan.kind == "unclear" or len(plan.message) < 2 and plan.kind == "new":
        if previous.get("clarification"):
            return previous, decision.ask(previous["clarification"])
        return previous, references.result("clarify", "你想查哪件事？可以直接描述发生了什么，以及你关心谁的责任或哪项要求。")
    fresh = plan.kind in {"report_new","cross_new","new"}
    current = {} if fresh else previous
    topic = plan.kind.split("_")[0] if plan.kind.startswith(("report_","cross_")) else "query"
    root = plan.message if fresh else current["root"]
    refinements = current.get("refinements", [])
    resolved = current.get("resolved_scope")
    if plan.kind == "refine":
        state, value = plan.refinement
        if state in {"unknown","unverified_version","version_not_found"}:
            reason = "unresolved_scope" if state=="unknown" else state
            frame = _forget_links(current) | {"gap_reason":reason}
            asked = plan.resumed or current.get("clarification")
            if asked and asked["slot"] in scope.BUSINESS:
                frame["resolved_scope"] = asked
            if asked and asked["slot"]=="version":
                frame["clarification"] = asked
                if state=="unknown":
                    return frame, decision.gap(reason,"还不能确定你指的版本。核对到年份或文号后，可以继续回复。")
            return frame, decision.gap(reason)
        if state == "replace":
            refinements = [dict(slot="purpose",value=value,turn=turn.revision+1)]
            resolved = None
        else:
            pending = plan.resumed or current["clarification"]
            if state == "detail":
                prompt = dict(pending, supplement=value,
                              question="已记下你补充的业务条件。还需要确认文件版本，请选一个版本或回复文号、年份。")
                return current | {"clarification":prompt}, decision.ask(prompt)
            if state == "unclear":
                pending = scope.narrower_prompt(pending,turn.message)
                reminder = measurements.remind(pending,turn.message) if pending.get("measure") else pending
                return current | {"clarification":pending}, decision.ask(reminder)
            if pending["slot"] in scope.BUSINESS:
                resolved = pending if pending.get("options") or pending.get("measure") else None
                # A corrected value invalidates the prior value and any choices made under it.
                for i, item in enumerate(refinements):
                    if item["slot"] == pending["slot"]:
                        refinements = refinements[:i]
                        break
            item = dict(slot=pending["slot"],value=value,turn=turn.revision+1)
            if pending.get("publications"):
                choice = pending["publications"][pending["options"].index(value)]
                _,supplement = docnames.split_supplement(turn.message)
                item.update(name="《"+choice["title"]+"》",publication=choice["source"],
                            publication_choice=pending, supplement=supplement or pending.get("supplement"))
                # Do not carry a business-branch proof across a change of publication.
                refinements = refinements[:next((i for i,r in enumerate(refinements)
                                                  if r["slot"]=="version"),len(refinements))]
                resolved = None
            if pending["slot"] in scope.BUSINESS and (detail := scope.qualifier(turn.message,value)):
                item["detail"] = detail
            refinements = [*refinements, item]
    delta = plan.delta
    if delta.conflicts or delta.ambiguous:
        if delta.conflicts:
            fields = "、".join(FACT_NAMES[k] for k in sorted(delta.conflicts))
            message = f"同一轮有互相冲突的信息，请明确{fields}。本轮条件均未写入。"
        else:
            message = "有多项条件或没有明确的待答项，请说明具体是哪一项。"
        frame = current or dict(root=root,topic=topic,facts={},basis={},refs=[],pending=[])
        if plan.path:
            frame.update(path=plan.path.model_dump(),business=True)
        return frame, references.result("clarify", message, conflicts=sorted(delta.conflicts))
    values, basis = facts.merge(current, delta, turn.revision+1)
    publication = next((r["publication"] for r in refinements if r.get("publication")),None)
    if plan.kind=="refine" and current.get("topic")=="cross" and publication:
        topic = "cross"
    if topic == "cross":
        if plan.kind=="cross_ref":
            handle,problem = references.choose(current,turn)
            if problem:
                return current,problem
            row = references.read(sources,handle)
            request = cross_route.PathRequest(start=row["unit_id"],hops=cross_route.depth(plan.message,1))
            root = f'从《{row["title"]}》{row["label"]}追溯{request.hops}跳'
            prefix = []
        else:
            request,prefix = (plan.path,[]) if fresh else cross_route.adjust(current,plan.change)
        if delta.values and not fresh:
            # A correction can invalidate the selected branch. Re-run from the start.
            request = request.model_copy(update={"option":1,"offset":0})
            prefix = []
        question = Question(question=root,facts=values)
        question._publication = publication
        out = agent(question,kind="cross",path=request,prefix=prefix)
        if (plan.change and plan.change[0] in {"branch","extend","next","previous"} and current.get("path_keys")
                and out["status"] in {"insufficient_path","option_unavailable"}):
            out["answer"] += "仍保留上次选中的路径。"
            return current,out
    elif topic == "report":
        out = agent(Question(question=root,facts=values),kind="report")
    else:
        # Only the original query and explicit answers to the active question are in scope.
        query = clarification.refined_query(root, refinements, getattr(sources,"base",None))
        if len(query) > 500:
            return current, decision.annotate(references.result("clarify",
                "原问题和补充内容合计过长。请把查询范围和问题合成一句较短的新问题。"),reason="query_length")
        request = Question(question=query, facts=values)
        request._publication = publication
        if refinements and refinements[-1]["slot"] in scope.BUSINESS:
            condition = resolved or {}
            key = "" if condition.get("measure") else refinements[-1]["value"]
            request._scope = dict(refinements[-1], options=condition.get("options",[]),
                                  version=condition.get("version"),predicate=condition.get("predicate"),
                                  support=condition.get("support",{}).get(key,[]))
            if condition.get("proofs"):
                request._scope.update(proofs=condition["proofs"],measure=condition.get("measure"))
        out = run(request)
        if (out.get("model_mode") == "replay" and out["status"] == "unavailable"
                and any(t.get("error") == "cache_miss" for t in out.get("trace",[]))):
            out = agent(request,kind="local")
        pending = out.get("clarification")
        # Address clarifications have their own bounded slots. They do not consume
        # the two permitted business/purpose refinements.
        used = sum(r["slot"] not in clarification.DOC_SLOTS for r in refinements)
        if pending and (used >= 2 or any(r["slot"] == pending["slot"] for r in refinements)):
            # A repeated question is not evidence that the user omitted another fact.
            out.pop("clarification")
            if out.get("decision",{}).get("partial"):
                out["status"] = "partial"
                out["answer"] = out["answer"].removesuffix(pending["question"]) + "本次未查到直接依据。"
                decision.annotate(out,reason="partial_evidence")
            else:
                out.update(decision.gap("unresolved_scope"))
                out.pop("sources",None)
            if "agent" in out:
                out["agent"]["stop"] = out["status"]
    if out["status"]=="invalid_evidence":
        return _forget_links(current),out
    if out["status"] == "outside":
        return {}, out
    retry_query = (topic=="query" and out["status"] in {"timeout","unavailable"} and
                   out.get("decision",{}).get("reason") in decision.SERVICE_ERRORS)
    if out["status"] in decision.FAILURES and not retry_query:
        # Preserve the context awaiting a refinement when no failure category is available.
        if (topic=="query" and (fresh and scope.individual(root) or resolved)
                and out["status"] in {"timeout","unavailable"}):
            retry = dict(root=root,topic=topic,facts=values,basis=basis,pending=[],refs=[],retry_query=True)
            if resolved:
                retry.update(resolved_scope=resolved,refinements=refinements)
            return retry,out
        return current, out
    if out["status"] == "empty" and not out.get("choices"):
        # Never keep offering a resolved question or leave old E-numbers active on a gap.
        if topic!="query":
            return {},out
        frame = dict(root=root, topic=topic, facts=values, basis=basis, pending=[], refs=[],
                     gap_reason=decision.annotate(out)["decision"]["reason"], refinements=refinements)
        if resolved:
            frame["resolved_scope"] = resolved
        return frame,out
    refs = references.handles(sources, out.get("citations", []))
    waiting = [k for k in out.get("missing", []) if k in reports.PROMPTS]
    frame = dict(root=root, topic=topic, facts=values, basis=basis, pending=waiting, refs=refs)
    if retry_query:
        frame["retry_query"] = True
    if refinements:
        frame["refinements"] = refinements
    if resolved:
        frame["resolved_scope"] = resolved
    if topic=="query" and not refinements and not out.get("clarification") and scope.individual(root):
        frame["recover_scope"] = True
    if out.get("clarification"):
        frame["clarification"] = out["clarification"]
    if topic=="report" and out.get("path_keys") and not waiting:
        # A later “继续追一跳” may extend this verified case to the reporting channel.
        seed = out["paths"][0]["unit_id"]
        frame.update(path=cross_route.PathRequest(start=seed,hops=len(out["path_keys"])).model_dump(exclude={"facts"}),
                     path_keys=out["path_keys"])
    if topic == "cross":
        if out.get("coverage") and not delta.values:
            shift = plan.change[0] if plan.change else ""
            history = current.get("previous_offsets",[])
            if shift=="next":
                frame["previous_offsets"] = [*history,current["path"].get("offset",0)]
            elif shift=="previous":
                frame["previous_offsets"] = history[:-1]
            elif shift in {"branch","retry"}:
                frame["previous_offsets"] = history
                if shift=="branch":
                    frame["next_offset"] = current.get("next_offset")
        if (more := out.get("coverage",{}).get("next_offset")) is not None:
            frame["next_offset"] = more
        frame.update(path=request.model_dump(exclude={"facts"}),prefix=prefix,
                     path_keys=out.get("path_keys",[]),
                     options=[{k:a[k] for k in ("option","labels","positions")} for a in out.get("alternatives",[])],
                     business=bool(waiting or values or any(c["origin"]=="support"
                                                          for c in out.get("citations",[]))))
    if plan.hypothetical and plan.kind!="refine":
        # A comparison has its own browsable history. It never replaces the active case.
        out["comparison"] = values
        out["answer"] = "本轮按假设条件比较，可在下方查原文。后续追问仍沿用原事件。\n" + out["answer"]
        frame = current
    return frame, out


def _forget_links(context):
    return {k:v for k,v in context.items()
            if k not in ("refs","focus","waiting_question","path_keys","options","prefix","previous_offsets","next_offset","clarification",
                         "resolved_scope","recover_scope","retry_query","retry_turn")}


def _retry(turn):
    return (turn.message.strip(" ！？。?!")=="重试本题" and turn.action in {"auto","followup"}
            and not turn.ref and not turn.facts)


def _saved(turn):
    return turn.model_dump(exclude={"revision"},exclude_defaults=True)


def interrupted(previous,turn,code,tool=None):
    """No late worker result is trusted, even for reconstructing the query."""
    if _retry(turn) and (previous.get("retry_query") or previous.get("retry_turn")):
        current = previous
    else:
        try:
            action = decide(previous,turn).kind
        except Exception:
            action = "new"
        current = {} if action in {"new","cross_new","report_new"} else previous
        current = current | {"retry_turn":_saved(turn)}
    return current,decision.failure(code,tool=tool) | dict(action="interrupted",model_mode="local")


def transition(sources, previous, turn, run,*,agent=None):
    """Pure turn boundary. The caller commits only after all reference checks succeed."""
    # Classify before consuming a pending retry or interpreting a short reply
    # as a clarification. The API still records the user's original wording.
    if not turn.ref and turn.action!="source" and not turn.facts:
        kind,body = conversation.interpret(turn.message)
        fresh = turn.action=="new" or bool(NEW.match(body))
        if fresh and not kind:
            kind,_ = conversation.interpret(NEW.sub("",body).strip())
        if kind:
            current = {} if fresh else previous
            return current,conversation.reply(kind,current)
        if body!=turn.message:
            turn = turn.model_copy(update={"message":body})
    if "retry_turn" in previous:
        if _retry(turn):
            turn = facts.Turn(revision=turn.revision,**previous["retry_turn"])
        previous = {k:v for k,v in previous.items() if k!="retry_turn"}
    elif _retry(turn) and not previous.get("retry_query"):
        out = decision.annotate(references.result("clarify","当前没有待重试的问题，请直接输入要查证的事项。"))
        return previous,out | dict(action="clarify",model_mode="local")
    action = "clarify"
    try:
        plan = decide(previous, turn, base=getattr(sources,"base",None))
        action = plan.kind
        scoped = agent or (lambda q,**ctx: run_scoped(sources,q,**ctx))
        current, reply = _answer(sources, previous, turn, plan, run,scoped)
        if action=="refine" and plan.hypothetical and reply["status"]!="invalid_evidence":
            current = previous
            if reply["status"]=="source_only":
                reply["comparison"] = plan.delta.values
                reply["answer"] = "本轮按假设条件比较，后续追问仍沿用原条件。\n" + reply["answer"]
    except cross_route.InvalidRequest as exc:
        current = {} if turn.action=="new" or NEW.match(turn.message) else previous
        reply = references.result("clarify",str(exc))
    except (Invalid, OSError, KeyError):
        # Do not expose old quotes after source drift. Keep facts for a later retry.
        current = _forget_links(previous)
        reply = references.result("invalid_evidence", MESSAGES["invalid_evidence"])
    temporary = (reply["status"] in {"timeout","graph_unavailable"} or
                 reply["status"]=="unavailable" and reply.get("decision",{}).get("reason") in
                 {*decision.SERVICE_ERRORS,"selection_unavailable"})
    if temporary and (not current.get("retry_query") or action in {"source","followup"}):
        # Report, path and citation requests must replay the exact user action,
        # including explicitly submitted facts. Never replay a model proposal.
        current = current | {"retry_turn":_saved(turn)}
    reply.setdefault("model_mode","local")
    reply.setdefault("citations",[])
    reply.setdefault("paths",[])
    reply["action"] = action
    reply["authority"] = "development"
    reply["published"] = False
    return current, decision.annotate(reply)
