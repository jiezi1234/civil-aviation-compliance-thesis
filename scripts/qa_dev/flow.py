"""Development workflow. No approved-fact or publication channel."""
from time import perf_counter
from typing import Literal,TypedDict
from pydantic import BaseModel,Field,ConfigDict,StrictBool,field_validator
from langgraph.graph import StateGraph, START, END

from caac_source_graph import Invalid, ensure
from . import answer,paths
from .provider import ProviderError


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid",str_strip_whitespace=True)
    question: str = Field(min_length=2,max_length=500)
    mode: Literal["vector","hybrid"] = "hybrid"
    hops: int = Field(default=2,ge=1,le=3,strict=True)
    max_paths: int = Field(default=10,ge=1,le=10,strict=True)
    top_k: int = Field(default=5,ge=1,le=5,strict=True)
    facts: dict[str,StrictBool] = Field(default_factory=dict)
    relations: list[str] = Field(default_factory=lambda:list(paths.RELATIONS))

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


class State(TypedDict, total=False):
    request: Question
    status: str
    trace: list
    intent: str
    terms: list
    anchors: list
    hits: list
    chosen: list
    paths: list
    missing: list
    sources: dict
    selection: dict
    citations: list
    degraded: str


def step(fn):
    def run(state):
        if state.get("status"):
            return {}
        start = perf_counter()
        error = None
        try:
            patch = fn(state)
        except ProviderError as e:
            patch,error = {"status":"unavailable"},str(e)
        except (Invalid,OSError,KeyError,ValueError) as e:
            patch,error = {"status":"invalid_evidence"},type(e).__name__
        timing = dict(stage=fn.__name__,ms=round((perf_counter()-start)*1000,2),
                      outcome=patch.get("status") or patch.get("degraded") or "ok")
        if error:
            timing["error"]=error
        return {**patch,"trace":state.get("trace",[])+[timing]}
    return run


def pipeline(corpus, index, settings, models, graph_reader=paths.live_paths):
    def parse(s):
        q = s["request"].question
        parsed = answer.parse(models,q)
        anchors,status = answer.anchor(q,corpus)
        if parsed["intent"]=="outside":
            status="outside"
        return dict(**parsed,anchors=anchors,status=status)

    def vector(s):
        vector = models.embed([s["request"].question])[0]
        hits = index.search(vector)
        if s["anchors"] and s["intent"] != "multi":
            hits = [hit for hit in hits if hit["unit_id"] in s["anchors"]]
        return dict(hits=hits,status=None if hits else "empty")

    def expand(s):
        req = s["request"]
        vector_ids = [hit["unit_id"] for hit in s["hits"]]
        if req.mode=="vector":
            return dict(chosen=vector_ids[:req.top_k],paths=[])
        if s["intent"]=="multi" and s["anchors"]:
            seeds = [k for k in vector_ids if k in s["anchors"]]
            if not seeds:
                return dict(status="insufficient_path")
        else:
            seeds = vector_ids
        try:
            found = graph_reader(settings,corpus,seeds,req)
        except paths.Unavailable as e:
            if s["intent"]=="multi":
                return dict(status="insufficient_path",degraded=str(e))
            return dict(chosen=vector_ids[:req.top_k],paths=[],degraded="graph_unavailable")
        ranked = paths.ranked_paths(found,s["intent"],s["terms"])
        # Re-rank only when a verified live path matches a question term.
        matches = {p["unit_id"] for p in ranked
                   if any(term in edge["target"] or edge["target"] in term
                          for term in s["terms"] for edge in p["steps"])}
        scores = {h["unit_id"]:h["score"] for h in s["hits"]}
        ordered = sorted(vector_ids,key=lambda u:-(scores[u]+(0.04 if u in matches else 0)))
        cross = []
        if s["intent"]=="multi":
            cross,blocked = paths.curated(corpus,seeds[0],req)
            if blocked:
                return dict(status="clarify",missing=sorted(blocked),paths=[])
            if not cross:
                return dict(status="insufficient_path",paths=[])
            # Keep the entire longest reachable chain, never an orphaned endpoint.
            chain = cross[0]
            prefix = [chain["unit_id"]]+[item["target"] for item in chain["steps"]]
            if len(prefix)>req.top_k:
                return dict(status="insufficient_path",paths=[])
            cross=[chain]
            ordered = list(dict.fromkeys(prefix+ordered))
        chosen = ordered[:req.top_k]
        ranked = [p for p in ranked if p["unit_id"] in chosen]
        ranked.sort(key=lambda p:chosen.index(p["unit_id"]))
        return dict(chosen=chosen, paths=(cross+ranked)[:req.max_paths])

    def hydrate(s):
        return dict(sources={f"E{i}":corpus.clause(uid) for i,uid in enumerate(s["chosen"],1)})

    def select(s):
        return dict(selection=answer.select(models,s["request"].question,s["sources"]))

    def verify(s):
        status,cites = answer.verify(s["selection"],s["sources"])
        # A uniquely named starting clause is user-provided scope. Keep it distinct
        # from model-selected evidence in both experiment arms. Never fill in a hop.
        if s["intent"]=="multi" and status=="source_only":
            cites = answer.include_anchor(s["request"].question,s["sources"],s["anchors"],cites)
        chosen = {c["unit_id"]:c for c in cites}
        display = []
        if s["request"].mode=="hybrid" and s["intent"]=="multi" and status=="source_only":
            chain = s["paths"][0]
            order = [chain["unit_id"]] + [e["target"] for e in chain["steps"]]
            if len(chosen)<2 or set(order[:len(chosen)]) != set(chosen):
                return dict(status="insufficient_path",citations=[],paths=[])
            steps = chain["steps"][:len(chosen)-1]
            for link in steps:
                for proof in link["evidence"]:
                    a,b,text=proof["span"]
                    ensure(chosen[proof["unit_id"]]["text"][a:b]==text, "Broken path evidence")
            display = [dict(chain,steps=steps)]
        else:
            for p in s.get("paths",[]):
                c=chosen.get(p["unit_id"])
                if c and p["source"]=="neo4j" and c["start"]<=p["focus_start"]<c["end"]:
                    display.append(dict(p, purpose="candidate_context"))
        return dict(status=status,citations=cites,paths=display)

    builder = StateGraph(State)
    previous = START
    for fn in [parse,vector,expand,hydrate,select,verify]:
        builder.add_node(fn.__name__,step(fn))
        builder.add_edge(previous,fn.__name__)
        previous=fn.__name__
    builder.add_edge(previous,END)
    return builder.compile()


def ask(workflow,corpus,request):
    state = workflow.invoke(dict(request=request,trace=[]))
    status=state["status"]
    if status!="source_only":
        state["paths"]=[]
    citations=state.get("citations",[])
    return dict(authority="development",published=False,release_id=corpus.release,
                status=status,answer=answer.compose(status,citations,state.get("missing",[])),
                **{k:state[k] for k in ("trace","intent","terms","missing","degraded","paths",
                                         "hits","chosen","sources","citations") if k in state})
