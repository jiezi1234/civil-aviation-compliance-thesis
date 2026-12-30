"""One QA agent for the HTTP, dialogue and CLI entry points."""
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, Field, ConfigDict, PrivateAttr, StrictBool, field_validator

from . import agent, conversation, cross_route, facts, paths, reports, routing
from .agent_tools import Toolset
from .corpus import Corpus


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid",str_strip_whitespace=True)
    # Filled by the dialogue controller only. Never accept a client-supplied scope or ID.
    _scope: dict | None = PrivateAttr(default=None)
    _publication: str | None = PrivateAttr(default=None)
    question: str = Field(min_length=1,max_length=500)
    mode: Literal["vector","hybrid"] = "hybrid"
    hops: int = Field(default=2,ge=1,le=3,strict=True)
    max_paths: int = Field(default=10,ge=1,le=10,strict=True)
    top_k: int = Field(default=5,ge=1,le=5,strict=True)
    facts: dict[str,StrictBool] = Field(default_factory=dict)
    relations: list[str] = Field(default_factory=lambda:list(paths.RELATIONS))

    @field_validator("question")
    @classmethod
    def not_truncated(cls,value):
        if len(value)<2 and not conversation.classify(value):
            raise ValueError("Incomplete question")
        return value

    @field_validator("facts")
    @classmethod
    def known_facts(cls,v):
        if set(v)-{"confirmed","reportable","emergency","is_atc","domestic"}:
            raise ValueError("Unknown scope fact")
        return v

    @field_validator("relations")
    @classmethod
    def allowed(cls,v):
        if not set(v)<=set(paths.RELATIONS) or len(v)!=len(set(v)):
            raise ValueError("Invalid or duplicate relation")
        return v


def run_scoped(sources,request,*,kind="query",index=None,settings=None,models=None,
               reader=paths.live_paths,as_of=None,path=None,prefix=(),handle=None,local=True):
    """Server-owned bindings never come from a model tool call or an HTTP question field."""
    problem = local_intent = None
    if kind=="query" and not (request.facts or request._scope or path or handle):
        local_intent,body = conversation.interpret(request.question)
        if not local_intent and body!=request.question and len(body)>=2:
            request = request.model_copy(update={"question":body})
    if kind=="query" and not local_intent and request.mode=="hybrid":
        try:
            path = cross_route.parse(request.question,request.hops,base=sources.base)
        except cross_route.InvalidRequest as exc:
            problem = str(exc)
        if path:
            kind = "cross"
            if "hops" in request.model_fields_set and path.hops>request.hops and not path.exact:
                path = path.model_copy(update={"hops":request.hops})
            path = path.model_copy(update={"max_paths":request.max_paths})
        elif routing.REPORT.search(request.question) and routing.REPORT_FOCUS.search(request.question):
            delta = facts.extract(facts.Turn(revision=0,message=request.question,facts=request.facts))
            if delta.conflicts:
                problem = "同一问题给出了相互冲突的事件条件，请先核实。"
            else:
                kind = "report"
                request = request.model_copy(update={"facts":facts.merge({},delta,1)[0]})
    tools = Toolset(sources,index,settings or {},models,request,reader=reader,as_of=as_of,
                    path=path,prefix=prefix,allow_local=(local or kind in {"cross","report"}))
    turn = agent.TurnAgent(tools,kind=kind,handle=handle)
    if local_intent:
        turn.intent = "conversation"
        turn.reply = conversation.reply(local_intent)
        return turn.output()
    if problem:
        turn.stop("clarify",problem)
        return turn.output()
    return agent.run(turn)


def pipeline(corpus,index,settings,models,graph_reader=paths.live_paths,*,explorer=None,sources=None):
    if sources is None:
        if explorer is None and isinstance(corpus,Corpus):
            explorer = cross_route.live(settings)
        sources = (reports.DialogueSources(corpus,explorer) if explorer else
                   SimpleNamespace(release=corpus.release,base=corpus,explorer=None,clause=corpus.clause))

    def execute(request,*,local=False,**context):
        return run_scoped(sources,request,index=index,settings=settings,models=models,
                          reader=graph_reader,local=local,**context)
    return execute


def ask(workflow,corpus,request,**context):
    return workflow(request,**context)
