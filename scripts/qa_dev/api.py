"""Loopback QA API. By default, models only replay locally cached public examples."""
from threading import Lock
from fastapi import FastAPI, HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from caac_source_graph import Invalid
from .provider import Models
from .demo import QUESTIONS
from .flow import Question, ask, pipeline
from .paths import live_paths


def make_app(corpus,index,settings,*,live=False,reader=live_paths):
    app = FastAPI(title="民航条款查证｜开发联调",version="0.1",
                  description="只返回带原文位置的开发样本和候选路径，未核准为合规结论。")
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","testserver"])
    slot = Lock()

    @app.get("/health")
    def health():
        return dict(release_id=corpus.release,clauses=len(corpus.rows),pieces=len(corpus.pieces),
                    live_models=live,published=False)

    @app.get("/examples")
    def examples():
        return QUESTIONS

    @app.get("/clauses/{uid}")
    def clause(uid:str):
        if uid not in corpus.rows:
            raise HTTPException(404,"不在本次开发范围")
        try:
            return corpus.clause(uid)
        except (Invalid,OSError):
            raise HTTPException(409,"原文核验未通过") from None

    def run(request,online):
        if not slot.acquire(blocking=False):
            raise HTTPException(429,"正在处理上一条问题")
        models = Models(settings,live=online,cache=not online,limit=3)
        try:
            graph=pipeline(corpus,index,settings,models,graph_reader=reader)
            data=ask(graph,corpus,request)
            data["model_mode"]="online" if online else "replay"
            return data
        finally:
            models.close()
            slot.release()

    @app.post("/ask")
    def query(request:Question):
        return run(request,live)

    @app.get("/examples/{key}")
    def replay(key:str):
        if key not in QUESTIONS:
            raise HTTPException(404,"未知示例")
        return run(Question(**QUESTIONS[key]),False)

    return app
