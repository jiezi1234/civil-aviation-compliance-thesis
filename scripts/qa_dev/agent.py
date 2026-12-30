"""Bounded LangGraph controller. Plan again after every observation, never execute model text."""
import re
from time import monotonic
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

import caac_source_graph as sg
from . import (answer, clarification, comparison, contrasts, cross_content, cross_reply, decision, followup, local_lookup,
               paths, references, reports, scope)
from .agent_planner import Action, Planner
from .agent_contract import observed_hits
from .agent_tools import Toolset, excerpt_of
from .cross_business import TRIGGER
from .cross_route import INTENT as CROSS_INTENT, bind_publication, substantive
from .cross_search import ADDRESS, read_suffix, readings
from .cross_store import LimitReached
from .provider import FAILURES, Models, ProviderError, reason

SEARCH,LOOKUP,FIND,GET = "search_clauses","lookup_entities","find_clause_paths","get_clauses"
EVENT = "外来物损伤航空器事件"


def model_failure(exc):
    code = reason(exc)
    if code=="JSONDecodeError":
        return "invalid_response"
    return code if code in decision.SERVICE_ERRORS else "model_unavailable"


class TurnAgent:
    def __init__(self,tools:Toolset,*,kind="query",handle=None):
        self.t,self.kind,self.handle = tools,kind,handle
        self.planner = Planner()
        self.intent,self.terms = "lookup",[]
        self.reply = None
        self.readings = []
        self.procedure_only = False
        self.selected = []
        self.seed = None
        self.searched = self.located = self.finished = False
        self.graph_required = False
        self.address = None
        self.plan_note = None
        self.reported_errors = 0
        self.last_action = None
        self.path_started = None
        self.last_observation = {}
        self.fallback = False
        self.lookup_failure = None
        self.compare_scope = False
        self.comparison = None

    def stop(self,status,detail=None):
        if status in answer.MESSAGES:
            self.reply = references.result(status,detail or answer.MESSAGES[status])
        else:
            self.reply = cross_reply.error(status)
            if detail:
                self.reply["answer"] = detail

    def _scoped_readings(self):
        t = self.t
        self.procedure_only = self.graph_required = self.located = False
        self.readings = reports.required_readings(t.req.facts)
        labels = {"notice":"事件通报","category":"事件分类","start":"确认条件",
                  "ordinary":"非紧急报告","deadline":"空管特殊情形"}
        t.trusted_labels = {labels[k]:t.sources.unit(k) for k in self.readings}
        t.mentions = list(t.trusted_labels)

    def prepare(self):
        t,req = self.t,self.t.req
        q = req.question
        if self.handle:
            t.granted.add(self.handle["unit_id"])
            self.selected = [self.handle["unit_id"]]
            return
        if t.path:
            self.intent,self.graph_required = "multi",True
            if t.explorer and (directory := getattr(t.base,"directory",None)):
                t.path,issue = bind_publication(t.path,q,req._publication,directory,t.explorer.catalog)
                if issue:
                    if isinstance(issue,dict):
                        self.reply = decision.ask(issue)
                    elif issue in ("unsupported_scope","insufficient_path"):
                        self.stop(issue)
                    else:
                        self.reply = decision.address_issue(t.base,q,issue)
                    self.reply["model_mode"] = "local"
                    return
                if t.path.start in t.explorer.catalog.members:
                    t.anchors = [t.path.start]
            t.mentions = [t.path.start]
            # An explicit versioned address is resolved by lookup_entities.
            # The required recall tool can use the local index without an embedding.
            if hasattr(t.base,"pilot"):
                t.force_lexical = True
            if req.top_k<2 or not t.allowed or ("hops" in req.model_fields_set and t.path.hops>req.hops):
                self.stop("insufficient_path")
                return
        elif self.kind=="report":
            self.intent,self.terms = "multi",[EVENT]
            # The event and the report threshold suffice for the form procedure. The
            # missing jurisdiction or ATC condition gates only the later timing link.
            self.procedure_only = bool("确认表" in q and req.facts.get("confirmed")
                    and req.facts.get("reportable") and reports.pending(req.facts)
                    and "REFINES_PROCEDURE" in t.allowed and req.top_k>=3)
            if self.procedure_only:
                self.graph_required = True
                t.max_hops,t.allowed,t.mentions = 1,["REFINES_PROCEDURE"],[EVENT]
            elif reports.required_readings(req.facts):
                self._scoped_readings()
            else:
                self.graph_required = True
                t.allowed = [r for r in t.allowed if r in {"REFINES_PROCEDURE","SPECIFIES_DEADLINE"}]
                t.max_hops = min(2,t.max_hops)
                t.mentions = [EVENT]
                if t.max_hops<2 or len(t.allowed)!=2:
                    self.stop("insufficient_path")
                    return
        elif self.kind=="local":
            self.intent = "lookup"
            t.force_lexical = True
            t.anchors, problem = answer.anchor(q,t.base,req._publication)
            if problem:
                self.reply = decision.address_issue(t.base,q,problem)
                return
        else:
            anchors, problem = answer.anchor(q,t.base,req._publication)
            if hasattr(t.base,"match_address"):
                if problem:
                    self.reply = decision.address_issue(t.base,q,problem)
                    self.reply["model_mode"] = "local"
                    return
                pending = clarification.broad_goal(q) if not anchors and req.mode=="hybrid" else None
                if pending:
                    self.reply = decision.ask(pending)
                    self.reply["model_mode"] = "local"
                    return
                # Fix requested contrasts before seeing retrieval results. A planner
                # that reads only the first hit may otherwise discard a whole arm.
                if (req.mode=="hybrid" and not req._scope and (anchors or scope.DOMAIN.search(q))
                        and getattr(t.models,"live",False)
                        and not CROSS_INTENT.search(q) and hasattr(t.base,"pilot")):
                    plan = comparison.prepare(t.models,q)
                    if isinstance(plan,dict):
                        self.reply = plan
                        return
                    if plan:
                        self.comparison = plan
                        self.intent,t.anchors = "condition",anchors
                        self.planner.enabled = False
                        return
                if req.mode=="hybrid" and len(anchors)==1 and local_lookup.original_request(q,t.base):
                    t.anchors,t.force_lexical = anchors,True
                    return
                if req.mode=="hybrid" and clarification.needs_event_check(q) and not CROSS_INTENT.search(q):
                    # Read the candidate conditions first. The selector is still needed
                    # if the verified passages contain no distinguishable alternatives.
                    t.anchors = anchors
                    self.planner.enabled = False
                    return
                if (req.mode=="hybrid" and (req._scope or scope.individual(q))
                        and not CROSS_INTENT.search(q) and not re.search("多份文件|跨文件|跨法规|多步流程",q)):
                    # The planner sees snippets only. Don't let an early one-result choice
                    # discard the very branch that would change the answer to a case.
                    self.compare_scope = True
                    self.intent = "condition"
                    t.anchors = anchors
                    if req._scope and (version := req._scope.get("version")):
                        allowed = [u for u in anchors or t.base.rows
                                   if t.base.rows[u].get("doc_version_id")==version]
                        if not allowed:
                            self.stop("invalid_evidence")
                            return
                        t.anchors = allowed
                    self.planner.enabled = False
                    return
            # An explicit full citation can be resolved in the linked sources even when
            # there is no matching vector in the smaller shared retrieval experiment.
            mentions = list(ADDRESS.finditer(q))
            if (req.mode=="hybrid" and t.explorer and len(mentions)==1 and len(mentions[0][0])<=220
                    and problem=="empty"):
                match = mentions[0]
                try:
                    suffix = read_suffix(q[match.end():])
                except ValueError:
                    suffix = "unsupported"
                if suffix or len(re.findall(references.LABEL,q))!=1:
                    self.stop("unsupported_scope")
                    return
                self.address = match[0]
                t.mentions = [self.address]
                t.allow_local = True
                return
            try:
                parsed = answer.parse(t.models,q)
            except ProviderError as exc:
                offline_library = hasattr(t.base,"pilot") and req.mode=="hybrid"
                if reason(exc)=="cache_miss" and (t.allow_local or offline_library):
                    parsed = dict(intent="lookup",terms=[])
                    t.force_lexical = offline_library
                elif offline_library and not (CROSS_INTENT.search(q) or
                                             re.search(r"多份文件|多步流程|跨文件|跨法规|不同文件",q)):
                    # A failed parse cannot authorize a substantive answer. Still let
                    # the user inspect verified originals. Avoid paid calls on an outage.
                    self.lookup_failure = model_failure(exc)
                    t.anchors = anchors
                    t.force_lexical = isinstance(t.models,Models) and t.models.budget is not None
                    self.planner.enabled = False
                    return
                else:
                    raise
            self.intent,self.terms = parsed["intent"],parsed["terms"]
            if self.intent=="outside":
                self.stop("outside")
                return
            if problem:
                self.reply = decision.address_issue(t.base,q,problem)
                return
            # Several independent questions do not require a path. A missing graph link
            # must not suppress the part supported by a directly retrieved provision.
            explicit_chain = CROSS_INTENT.search(q) or re.search(r"多份文件|多步流程|跨文件|跨法规|不同文件",q)
            self.graph_required = (req.mode=="hybrid" and self.intent=="multi"
                                   and (not hasattr(t.base,"pilot") or bool(explicit_chain)))
            if self.intent!="multi" or not self.graph_required and hasattr(t.base,"pilot"):
                t.anchors = anchors
            t.check_roles = not self.graph_required and req.mode=="hybrid"
            t.mentions = self.terms or [q[:240]]
        self.planner.begin(t)

    def ranked(self):
        t = self.t
        if self.compare_scope:
            return contrasts.readings(t.req.question,t.hits,t.req.top_k,t.req._scope)
        ids = [h["unit_id"] for h in t.hits]
        if not t.roles:
            return ids[:t.req.top_k]
        matched = {p["unit_id"] for p in t.roles
                   if any(term in edge["target"] or edge["target"] in term
                          for term in self.terms for edge in p["steps"])}
        scores = {h["unit_id"]:h["score"] for h in t.hits}
        return sorted(ids,key=lambda u:-(scores[u]+(0.04 if u in matched else 0)))[:t.req.top_k]

    def _read_action(self,ids):
        if not ids:
            self.stop("empty")
            return
        if len(ids)>self.t.req.top_k:
            self.stop("budget_exceeded")
            return
        self.selected = list(ids)
        return Action(GET,dict(clause_version_ids=self.selected))

    def _graph_action(self):
        t = self.t
        if not self.seed or not t.allowed or not t.remaining()["paths"]:
            self.stop("insufficient_path")
            return
        depth = t.max_hops
        # Seek a complete procedure first. Reconsider the depth if its observation lacks timing.
        if self.kind=="report" and not t.graph_calls and t.max_paths>1:
            depth = 1
        return Action(FIND,dict(start_clause_version_id=self.seed,max_hops=depth,
                                max_paths=t.remaining()["paths"],relation_types=t.allowed))

    def _locate_or_expand(self):
        """An unambiguous trigger in the recall set can be used without a second index read."""
        t = self.t
        names = [LOOKUP]
        if not t.path and t.allowed and t.explorer:
            seeds = [h["unit_id"] for h in t.hits if h["unit_id"] in t.explorer.catalog.outgoing]
            if self.kind=="report":
                seeds = [uid for uid in seeds if any(m["event"]==EVENT for m in
                         TRIGGER.finditer(excerpt_of(t.base.rows[uid])))]
            if len(seeds)==1:
                self.seed = seeds[0]
                names.append(FIND)
        return names,Action(LOOKUP,dict(mentions=t.mentions))

    def actions(self):
        """Mandatory checks bound the decision space. The model can stop at text or request graph context."""
        t = self.t
        if self.handle:
            return [GET],self._read_action(self.selected)
        if not self.searched:
            return [SEARCH],Action(SEARCH,dict(query=t.req.question))
        if self.address:
            if not self.located:
                return [LOOKUP],Action(LOOKUP,dict(mentions=t.mentions,entity_types=["Clause"]))
            return [GET],self._read_action([self.seed])
        if self.readings:
            if not self.located:
                return [LOOKUP],Action(LOOKUP,dict(mentions=t.mentions))
            return [GET],self._read_action(list(t.trusted_labels.values()))
        if t.last_search and t.last_search.status=="source_only":
            chain = t.last_search.routes[t.last_plan.option-1]
            missing_time = not self.procedure_only and (self.kind=="report" or "报告时限" in t.req.question)
            if missing_time and not any(e.kind=="SPECIFIES_DEADLINE" for e in chain):
                if t.last_plan.hops<t.max_hops and t.remaining()["paths"]:
                    return [FIND],self._graph_action()
                self.stop("insufficient_path")
                return [],None
            plan = readings(t.last_search,t.last_plan,t.req.top_k)
            return [GET],self._read_action(plan.units)
        if self.graph_required:
            if not self.located and not t.graph_calls:
                return self._locate_or_expand()
            return [FIND],self._graph_action()
        if self.comparison or self.compare_scope or t.req.mode=="vector" or t.lookup_mode=="lexical" or self.fallback:
            return [GET],self._read_action(self.ranked())
        # For ordinary questions the first passages may already suffice. A model can also request
        # related clauses directly from the discovered hits, or resolve role candidates first.
        names = [GET] if self.located else [GET,LOOKUP]
        if t.allowed and t.explorer and any(u in t.explorer.catalog.outgoing for u in t.seeds):
            names.append(FIND)
        default = (self._read_action(self.ranked()) if self.located or (self.intent=="lookup" and not self.terms)
                   else Action(LOOKUP,dict(mentions=t.mentions)))
        return names,default

    def decide(self):
        t = self.t
        t.check()
        if not t.remaining()["calls"]:
            raise LimitReached
        names,default = self.actions()
        if self.reply:
            return
        proposed = default
        # A shared first retrieval, source-only followups and fact gates are backend operations.
        if (self.searched and not self.handle and not self.address and not self.readings and not t.path
                and t.lookup_mode!="lexical" and not self.fallback):
            proposed = self.planner.choose(t,names,default)
        if proposed.name==GET:
            if not self.selected:
                self.selected = self.ranked()
            if t.last_search and t.last_search.status=="source_only":
                # An answer must include *all* supports even if the model omitted an ID.
                expected = self.selected
                proofs = readings(t.last_search,t.last_plan,t.req.top_k).proofs
                if (set(proposed.args.get("clause_version_ids",[]))!=set(expected)
                        or not set(proposed.args.get("evidence_ids",[]))<=set(proofs)):
                    self.planner.errors.append("incomplete_evidence_request")
                    proposed = Action(GET,dict(clause_version_ids=expected))
                # IDs derived from the observed graph, never from the user's question.
                proposed.args["evidence_ids"] = proofs
            elif proposed.by!="policy":
                ids = proposed.args.get("clause_version_ids")
                if not ids or proposed.args.get("evidence_ids") or not set(ids)<=set(self.selected):
                    self.planner.errors.append("unusable_selection")
                    proposed = Action(GET,dict(clause_version_ids=self.selected))
                elif (hasattr(t.base,"pilot") and t.req.mode=="hybrid" and t.hits
                      and (first := t.hits[0]["unit_id"]) in self.selected and first not in ids
                      and len(ids)<t.req.top_k and contrasts.named_measure(t.req.question,t.hits[0])):
                    self.selected = [first,*ids]
                    proposed = Action(GET,dict(clause_version_ids=self.selected))
                else:
                    self.selected = ids
        if proposed.name==FIND:
            if self.seed and proposed.args.get("start_clause_version_id")!=self.seed:
                self.planner.errors.append("wrong_seed")
                proposed = default
            if proposed.name==FIND and not self.path_started:
                self.path_started = monotonic()
        self.last_action = proposed

    def execute(self):
        a = self.last_action
        self.last_observation = self.t.invoke(a.name,a.args,by=a.by)
        if len(self.planner.errors)>self.reported_errors:
            step = self.t.trace[-1]
            step["guard"] = self.planner.errors[-1]
            # Schema rejection happens before a tool is invoked. A dispatcher rejection
            # is already a separate step, so point to that step instead of counting it twice.
            if self.planner.rejected:
                step["guard_detail"] = self.planner.rejected
                self.planner.rejected = None
            elif step["guard"] in {"invalid_args","unresolved_mention"} and len(self.t.trace)>1:
                step["replaces"] = self.t.trace[-2]["order"]
            self.reported_errors = len(self.planner.errors)

    def choose_seed(self):
        t = self.t
        if t.path or self.address or self.kind=="report":
            needed = t.path.start if t.path else self.address or EVENT
            groups = [g for g in t.results if g["mention"]==needed or
                      (self.kind=="report" and any(c["entity_type"]=="Event" for c in g["candidates"]))]
            if len(groups)!=1 or groups[0]["match_status"]!="ok":
                if not groups and self.last_action.by!="policy":
                    self.located = False
                    self.planner.enabled = False
                    self.planner.errors.append("unresolved_mention")
                    return
                status = "clarify" if groups and groups[0]["match_status"]=="ambiguous" else "empty"
                self.reply = (decision.address_issue(t.base, self.address, status)
                              if self.address else cross_reply.error(status))
                return
            self.seed = groups[0]["candidates"][0]["seed_clause_version_ids"][0]
        else:
            unique = [c["seed_clause_version_ids"][0] for g in t.results if g["match_status"]=="ok"
                      for c in g["candidates"]]
            ids = list(dict.fromkeys(unique+[h["unit_id"] for h in t.hits]))
            self.seed = next((u for u in ids if u in t.explorer.catalog.outgoing),None) if t.explorer else None

    def observe(self):
        t,a,data = self.t,self.last_action,self.last_observation
        status = data["status"]
        if status=="invalid_args" and a.by!="policy":
            self.planner.errors.append("invalid_args")
            self.planner.enabled = False
            return
        if status=="invalid_args":
            self.stop("invalid_evidence","本轮工具参数未通过核验，无法完成查证。")
            decision.annotate(self.reply,reason="tool_rejected")
            return
        graph_timeout = status=="timeout" and a.name in {FIND,LOOKUP} and t.remaining()["time_ms"]>0
        if data.get("error")=="graph_unavailable" or graph_timeout:
            if self.procedure_only:
                t.degraded = "graph_unavailable"
                self._scoped_readings()
            elif self.graph_required or self.address or self.readings:
                self.stop("timeout" if graph_timeout else "graph_unavailable")
            else:
                self.fallback = True
                t.degraded = "graph_unavailable"
            return
        if status=="timeout":
            self.reply = decision.failure("tool_timeout",tool=a.name)
            return
        if status in {"invalid_evidence","budget_exceeded"}:
            self.stop(status)
            return
        if status=="unavailable":
            code = data.get("error")
            if code=="cache_miss":
                self.stop("unavailable")
            else:
                self.reply = decision.failure(code if code in decision.SERVICE_ERRORS else "index_unavailable")
            return
        self.planner.observe(a,data)
        if a.name==SEARCH:
            self.searched = True
            if not t.hits and not self.graph_required and not self.readings and not self.address:
                if self.lookup_failure:
                    self.reply = decision.failure(self.lookup_failure)
                elif t.degraded in {"vector_unavailable","keyword_unavailable"}:
                    self.reply = decision.failure("index_incomplete")
                else:
                    self.stop("clarify" if status=="ambiguous" else "empty")
        elif a.name==LOOKUP:
            self.located = True
            if self.graph_required or self.address:
                self.choose_seed()
        elif a.name==FIND:
            self.seed = t.root
            if t.last_search.status!="source_only":
                if self.procedure_only:
                    t.degraded = "insufficient_path"
                    self._scoped_readings()
                    return
                # A model can select only a subset of the permitted relations. If that did
                # not connect the requested concepts, let it widen the query at the same root.
                if (self.kind=="report" and t.last_search.status=="insufficient_path"
                        and set(t.last_plan.relations)<set(t.allowed) and t.remaining()["paths"]):
                    return
                if self.graph_required:
                    self.reply = self.present()
                else:
                    self.fallback = True
                    t.degraded = "insufficient_path"
        elif a.name==GET:
            if status!="ok" or set(self.selected)!=set(t.read):
                self.stop("invalid_evidence")
            else:
                self.finished = True

    def present(self):
        t = self.t
        return cross_reply.present(t.explorer.catalog,t.last_search,t.last_plan,t.req.top_k,
                                   self.path_started,fetched=t.read)

    def answer_from_path(self,out,question=""):
        """For a natural question, a graph path alone is not a response to the user's question."""
        t = self.t
        path_text = out["answer"]
        try:
            finding = cross_content.assess(t.models,t.explorer.catalog,t.last_plan,out,question,
                                            t.req.question,development=hasattr(t.base,"pilot"))
        except ProviderError:
            return decision.annotate(out | dict(status="unavailable",degraded="selection_unavailable",
                                      answer=decision.GAPS["selection_unavailable"]+"\n"+path_text),
                                     reason="selection_unavailable")
        if finding["citations"] and not cross_reply.within_scope(
                t.explorer.catalog,t.last_plan,out["paths"],finding["citations"]):
            finding = decision.gap("no_direct_evidence","选出的句子超出已核对的引用范围，不能据此回答。")
        if not finding["citations"]:
            # Retain the checked path for inspection, but never imply it proved the answer.
            out.update({k:v for k,v in finding.items() if k not in ("paths","citations")})
            out["answer"] += "\n下方路径仅展示条文之间的关联。\n"+path_text
            if question:
                out["unanswered"] = question
                if out["status"]=="empty":
                    out["status"] = "partial"
                    decision.annotate(out,reason="partial_evidence",partial=True)
                else:
                    out["decision"]["partial"] = True
            return out
        # Keep the selected sentence and the complete path evidence under the same E-number.
        for i,base in enumerate(out["citations"]):
            ref = base["ref"]
            selected = [c for c in finding["citations"] if c["ref"]==ref]
            if selected:
                lo = min(c.get("lead_start",c["start"]) for c in selected)
                hi = max(c["end"] for c in selected)
                out["citations"][i] = references.excerpt(
                    out["sources"][ref],ref,min(base["start"],lo),
                    max(base["end"],hi),origin=base["origin"])
        out["answer"] = finding["answer"]+"\n"+out["answer"]
        out.update({k:v for k,v in finding.items() if k in ("status","decision","clarification","unanswered")})
        return out

    def render(self):
        t = self.t
        t.check()
        if self.handle:
            return self._reference()
        if self.address:
            row = t.read[self.seed]
            out = references.result("source_only","已按文件名和条号核对关联库中的原文。",
                                    model_mode="local",route="local_lookup")
            return out | dict(sources={"E1":row},citations=[references.excerpt(row,"E1",origin="local_lookup")])
        if self.readings:
            return reports.scoped_answer({k:t.read[t.sources.unit(k)] for k in self.readings},t.req.facts)
        if t.last_search and t.last_search.status=="source_only":
            out = self.present()
            if self.procedure_only:
                return reports.from_procedure(out,t.req.facts)
            if self.kind=="query" and not t.path:
                return self.answer_from_path(out)
            if t.path and (question := substantive(t.req.question)):
                if out["status"]=="source_only" and len(out["paths"])==1:
                    return self.answer_from_path(out,question)
                out["answer"] += "\n涉及多条路径，尚未核对附带的业务问题。请限定一条路径再查证。"
                out.update(status="partial",unanswered=question)
                return decision.annotate(out,reason="partial_evidence",partial=True)
            return reports.from_path(out,t.req.facts) if self.kind=="report" else out
        sources = {f"E{i}":t.read[uid] for i,uid in enumerate(self.selected,1)}
        if self.compare_scope and not t.req._scope:
            pending = contrasts.discover(t.req.question,sources)
            if pending:
                return decision.ask(pending) | dict(model_mode="local")
        if (t.lookup_mode=="lexical" and not self.comparison) or self.lookup_failure:
            matches = local_lookup.lookup(t.base,t.req.question,selected=t.read,publication=t.req._publication)
            return decision.failure(self.lookup_failure,matches) if self.lookup_failure else matches
        try:
            if self.comparison:
                out = comparison.assess(t.models,t.req.question,sources,self.comparison)
            else:
                out = decision.assess(t.models,t.req.question,sources,development=hasattr(t.base,"pilot"),
                                      compare_scope=self.compare_scope)
        except ProviderError as exc:
            if not hasattr(t.base,"pilot") or t.req.mode!="hybrid" or str(exc) not in FAILURES-{"cache_miss"}:
                raise
            return decision.failure(model_failure(exc),local_lookup.lookup(t.base,t.req.question,selected=t.read,publication=t.req._publication))
        cites = out["citations"]
        if not cites:
            if (out["status"]=="empty" and t.degraded in {"vector_unavailable","keyword_unavailable"}
                    and out["decision"]["reason"]=="no_direct_evidence"):
                return decision.failure("index_incomplete")
            return out
        if t.req._scope and not contrasts.covers(t.req._scope, sources, cites):
            return decision.gap("no_direct_evidence")
        if not self.comparison and out["status"]=="source_only" and hasattr(t.base,"pilot") and t.req.mode=="hybrid":
            complete = contrasts.include_limits(t.req.question,sources,cites)
            if not complete:
                return decision.gap("no_direct_evidence")
            if complete!=cites:
                cites = complete
                out.update(citations=cites,answer=answer.compose(out["status"],cites,[]))
        if self.intent=="multi" and out["status"]=="source_only":
            cites = answer.include_anchor(t.req.question,sources,t.anchors,cites)
            out.update(citations=cites,answer=answer.compose(out["status"],cites,[]))
        chosen = {c["unit_id"]:c for c in cites}
        display = []
        ranked = paths.ranked_paths(t.roles,self.intent,self.terms)
        for p in sorted(ranked,key=lambda p:self.selected.index(p["unit_id"]) if p["unit_id"] in self.selected else 99):
            c = chosen.get(p["unit_id"])
            if c and p["source"]=="neo4j" and c["start"]<=p["focus_start"]<c["end"]:
                display.append(dict(p,purpose="candidate_context"))
        evidence = {c["ref"]:sources[c["ref"]] for c in cites}
        return out | dict(sources=evidence, chosen=self.selected,paths=display[:t.req.max_paths])

    def _reference(self):
        t = self.t
        class Checked:
            def clause(_,uid):
                return t.read[uid]
        if self.kind=="source":
            return references.original(Checked(),self.handle)
        if getattr(t.models,"live",False) and hasattr(t.base,"pilot") and comparison.requested(t.req.question):
            # Verify the historical handle *before* re-reading the clause for comparison.
            row = references.read(Checked(),self.handle)
            plan = comparison.prepare(t.models,t.req.question)
            if isinstance(plan,dict):
                return plan
            if plan:
                sources = {self.handle["ref"]:row}
                self.comparison = plan
                out = comparison.assess(t.models,t.req.question,sources,plan)
                return out | dict(sources=sources if out["citations"] else {},model_mode="online")
        return followup.query(Checked(),self.handle,t.req.question)

    def output(self):
        t = self.t
        out = decision.annotate(self.reply)
        out.setdefault("citations",[])
        out.setdefault("paths",[])
        out.setdefault("model_mode","online" if getattr(t.models,"live",False) else "replay")
        if self.kind in {"source","followup"} and not self.comparison:
            out["model_mode"] = "local"
        directory = getattr(t.base,"directory",None)
        if (directory and self.kind in {"query","local"} and not t.anchors and not t.path
                and out["status"] in {"source_only","clarify","partial"}):
            ids = {c["unit_id"] for c in out["citations"]}
            ids.update(p["unit"] for p in (out.get("clarification") or {}).get("proofs",[]))
            if issue := directory.citation_check(ids,t.req.question):
                mode = out["model_mode"]
                out = (decision.ask(issue.pending) if issue.pending else
                       decision.address_issue(t.base,t.req.question,issue.state))
                out["model_mode"] = mode
        if out["citations"] and directory:
            details = {c["ref"]:directory.information(c["unit_id"],c["label"]) for c in out["citations"]}
            if any(d.get("conflict") for d in details.values()):
                out = decision.address_issue(t.base,t.req.question,"conflicting_sources")
                out["model_mode"] = "local"
            elif any(details.values()):
                out["document_info"] = details
        if out["status"] in decision.FAILURES and out["citations"]:
            out["candidate_only"] = True
        if t.degraded:
            out["degraded"] = t.degraded
        sources = {e["by"] for e in t.trace}
        if (self.kind=="query" and self.planner.attempts and t.hits and t.trace
                and t.trace[0]["tool"]==SEARCH and t.trace[0]["status"]=="ok"):
            # Only catalog IDs from the bounded planner view. These do not grant reading rights.
            t.trace[0]["candidate_ids"] = [h["clause_version_id"] for h in observed_hits(t.hits)]
        mode = "model" if "model" in sources else "replay" if "replay" in sources else "policy"
        out["agent"] = dict(request_id=t.request_id,release_id=t.release,as_of=t.as_of,mode=mode,
                            tools=t.trace,remaining=t.remaining(),planner_errors=self.planner.errors,
                            elapsed_ms=round((monotonic()-t.started)*1000,2),stop=out["status"],
                            validity="unknown",graph_hops=t.depth)
        if isinstance(t.models,Models) and t.models.live:
            out["agent"]["inference"] = t.models.stats()
        out["trace"] = [dict(stage=e["tool"],ms=e["elapsed_ms"],outcome=e["status"],
                             **{k:e[k] for k in ("error","diagnostic","guard","guard_detail","replaces")
                                if k in e}) for e in t.trace]
        if self.plan_note:
            out["trace"].append(self.plan_note)
        # Unselected retrieval snippets must not disclose a deadline behind a pending fact gate.
        show_hits = (self.kind=="query" and out["status"]=="source_only"
                     and not self.graph_required and not self.address)
        return out | dict(authority="development",published=False,intent=self.intent,terms=self.terms,
                          release_id=t.release,hits=t.hits if show_hits else [])


class State(TypedDict):
    turn: TurnAgent


def guarded(method):
    def node(state):
        turn = state["turn"]
        try:
            if method=="render":
                turn.reply = turn.render()
                turn.t.check()
            else:
                getattr(turn,method)()
        except ProviderError as exc:
            turn.plan_note = dict(stage=method,error=reason(exc),outcome="unavailable")
            if str(exc) not in FAILURES-{"cache_miss"}:
                turn.stop("unavailable")
            else:
                turn.reply = decision.failure(model_failure(exc))
        except LimitReached:
            turn.stop("budget_exceeded")
        except TimeoutError:
            turn.reply = decision.failure("turn_timeout")
        except (sg.Invalid,OSError,KeyError,ValueError):
            turn.stop("invalid_evidence")
        return {"turn":turn}
    return node


def build():
    graph = StateGraph(State)
    for name in ("prepare","decide","execute","observe","render"):
        graph.add_node(name,guarded(name))
    graph.add_edge(START,"prepare")
    for node,next_step in (("prepare","decide"),("decide","execute"),("execute","observe")):
        graph.add_conditional_edges(node,lambda s,n=next_step: END if s["turn"].reply else n,[END,next_step])
    graph.add_conditional_edges("observe",lambda s: END if s["turn"].reply else
                                "render" if s["turn"].finished else "decide",[END,"render","decide"])
    graph.add_edge("render",END)
    return graph.compile()


ENGINE = build()


def run(turn):
    state = ENGINE.invoke({"turn":turn},config={"recursion_limit":3*turn.t.limit+6})
    return state["turn"].output()
