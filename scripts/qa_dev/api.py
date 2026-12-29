"""Loopback QA API. By default, models only replay locally cached public examples."""
from threading import Lock
from contextlib import contextmanager
from fastapi import FastAPI, HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from caac_source_graph import Invalid
from .provider import CHAT_MODELS, Models
from .corpus import MODEL
from .demo import QUESTIONS
from .agent_contract import REGISTRY, functions
from .flow import Question, ask, pipeline
from .paths import live_paths
from .reports import DialogueSources
from .dialogue_api import mount
from .ui import attach
from .cross_route import live as live_explorer
from .cross_reply import query as trace_path
from .cross_search import PathRequest
from .development_index import DevelopmentIndex
from .retrieval import Index


def make_app(corpus,index,settings,*,live=False,provider="dashscope",reader=live_paths,
             session_path=":memory:",explorer=None):
    app = FastAPI(title="民航合规问答 Agent｜开发联调",version="0.7",
                  description="只返回带原文位置的开发样本和候选路径，未核准为合规结论。")
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","testserver"])
    slot = Lock()
    explorer = explorer or live_explorer(settings)
    sources = DialogueSources(corpus,explorer)
    expanded = isinstance(index, DevelopmentIndex)
    retrieval = dict(scope="development" if expanded else "pilot",
                     vector_pieces=len(corpus.pieces), keyword_clauses=len(corpus.rows) if expanded else 0,
                     methods=["chroma","fts5"] if expanded else ["chroma"],
                     fusion="rrf" if expanded else None)

    @app.get("/health")
    def health():
        return dict(release_id=corpus.release,dialogue_release=sources.release,
                    clauses=len(corpus.rows),pieces=len(corpus.pieces),retrieval=retrieval,
                    cross=explorer.catalog.describe(),live_models=live,published=False,
                    chat_model=CHAT_MODELS[provider] if live else None,embedding_model=MODEL,
                    agent=dict(engine="LangGraph",tools=list(REGISTRY),read_only=True,
                               decision_policy="evidence-v1",tool_diagnostics="v1"))

    @app.get("/agent/tools", summary="问答 Agent 使用的只读工具及参数定义")
    def contracts():
        # No endpoint is exposed for executing a tool outside the current turn.
        return dict(tools=functions(REGISTRY),read_only=True,release_id=sources.release,
                    published=False,validity="unknown")

    @app.get("/examples")
    def examples():
        return QUESTIONS

    @app.get("/clauses/{uid}")
    def clause(uid:str):
        if uid not in corpus.rows and uid not in sources.extra_ids and uid not in explorer.catalog.members:
            raise HTTPException(404,"不在本次开发范围")
        try:
            return sources.clause(uid)
        except (Invalid,OSError):
            raise HTTPException(409,"原文核验未通过") from None

    @contextmanager
    def exclusive():
        if not slot.acquire(blocking=False):
            raise HTTPException(429,"正在处理上一条问题")
        try:
            yield
        finally:
            slot.release()

    pilot_index = None

    def run(request,online,*,public_replay=False,**context):
        nonlocal pilot_index
        base, lookup, evidence = corpus, index, sources
        if expanded and public_replay:
            # The published demonstration decisions refer to the fixed 70-clause experiment.
            # Never substitute those cached decisions into a new live request.
            base = corpus.pilot
            if pilot_index is None:
                pilot = Index(base)
                pilot.open()
                pilot_index = pilot
            lookup, evidence = pilot_index, DialogueSources(base,explorer)
        models = Models(settings,live=online,cache=not online,limit=9,
                        provider=provider if online else "dashscope")
        try:
            graph=pipeline(base,lookup,settings,models,graph_reader=reader,sources=evidence)
            data=ask(graph,base,request,**context)
            data["retrieval_scope"] = "development" if expanded and not public_replay else "pilot"
            data.setdefault("model_mode","online" if online else "replay")
            return data
        finally:
            models.close()

    @app.post("/paths", summary="从指定条款沿 Neo4j 关系追溯一至三跳")
    def paths(request:PathRequest):
        with exclusive():
            return trace_path(explorer,request)

    @app.post("/ask")
    def query(request:Question):
        with exclusive():
            return run(request,live)

    @app.get("/examples/{key}",summary="仅回放公开样例，实时提问请使用 POST /ask")
    def replay(key:str):
        if key not in QUESTIONS:
            raise HTTPException(404,"未知示例")
        with exclusive():
            return run(Question(**QUESTIONS[key]),False,public_replay=True)

    mount(app, sources, session_path, exclusive, lambda request,**ctx: run(request,live,local=True,**ctx))
    attach(app)
    return app
