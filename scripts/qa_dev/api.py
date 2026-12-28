"""Loopback QA API. By default, models only replay locally cached public examples."""
from threading import Lock
from contextlib import contextmanager
from fastapi import FastAPI, HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from caac_source_graph import Invalid
from .provider import Models
from .demo import QUESTIONS
from .flow import Question, ask, pipeline
from .paths import live_paths
from .reports import DialogueSources
from .dialogue_api import mount
from .ui import attach


def make_app(corpus,index,settings,*,live=False,reader=live_paths,session_path=":memory:"):
    app = FastAPI(title="民航条款查证｜开发联调",version="0.2",
                  description="只返回带原文位置的开发样本和候选路径，未核准为合规结论。")
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","testserver"])
    slot = Lock()
    sources = DialogueSources(corpus)

    @app.get("/health")
    def health():
        return dict(release_id=corpus.release,dialogue_release=sources.release,
                    clauses=len(corpus.rows),pieces=len(corpus.pieces),
                    live_models=live,published=False)

    @app.get("/examples")
    def examples():
        return QUESTIONS

    @app.get("/clauses/{uid}")
    def clause(uid:str):
        if uid not in corpus.rows and uid not in sources.extra_ids:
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

    def run(request,online):
        models = Models(settings,live=online,cache=not online,limit=3)
        try:
            graph=pipeline(corpus,index,settings,models,graph_reader=reader)
            data=ask(graph,corpus,request)
            data["model_mode"]="online" if online else "replay"
            return data
        finally:
            models.close()

    @app.post("/ask")
    def query(request:Question):
        with exclusive():
            return run(request,live)

    @app.get("/examples/{key}")
    def replay(key:str):
        if key not in QUESTIONS:
            raise HTTPException(404,"未知示例")
        with exclusive():
            return run(Question(**QUESTIONS[key]),False)

    mount(app, sources, session_path, exclusive, lambda request: run(request,live))
    attach(app)
    return app
