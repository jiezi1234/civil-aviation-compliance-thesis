"""Session credentials are sent as bearer headers, never in URLs."""
from contextlib import asynccontextmanager, suppress

import asyncio
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .dialogue import transition
from .facts import Turn
from .sessions import SessionError, Sessions


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)


def record(turn, reply):
    """Minimal UI history. Never persist complete model, retrieval or prompt payloads."""
    item = dict(revision=turn.revision+1, message=turn.message)
    for k in ("answer","status","action","comparison","missing","model_mode","degraded"):
        if k in reply:
            item[k] = reply[k]
    item["citations"] = [
        {k:c[k] for k in ("ref","unit_id","title","label","focus","url","origin","start","end")}
        for c in reply["citations"]]
    item["paths"] = [dict(source=p["source"], relations=[s["relation"] for s in p["steps"]])
                     for p in reply["paths"]]
    return item


def mount(app, sources, path, exclusive, run):
    store = Sessions(sources.release, path)
    bearer = HTTPBearer(auto_error=False)

    async def expire():
        while True:
            await asyncio.sleep(60)
            store.purge()

    @asynccontextmanager
    async def lifespan(_):
        task = asyncio.create_task(expire())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            store.close()

    router = APIRouter(prefix="/sessions", tags=["多轮对话"], lifespan=lifespan)

    @app.middleware("http")
    async def prevent_cache(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/sessions"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(SessionError)
    async def invalid_session(_, exc):
        return JSONResponse(status_code=exc.status, content={"detail":str(exc)})

    def token(auth=Depends(bearer)):
        if not auth or len(auth.credentials) != 43:
            raise HTTPException(401,"请使用有效的会话凭证。",headers={"WWW-Authenticate":"Bearer"})
        return auth.credentials

    @router.post("", status_code=201, summary="创建会话，返回本次访问凭证")
    def create():
        key, snapshot = store.create()
        return dict(token=key, session=snapshot.public())

    @router.get("/current", summary="恢复当前上下文与最近对话")
    def current(key=Depends(token)):
        return store.read(key).public()

    @router.post("/turns", summary="提问、补充条件、追问或回查引用")
    def respond(turn:Turn, key=Depends(token)):
        with exclusive():
            before = store.read(key,turn.revision)
            context, reply = transition(sources, before.context, turn, run)
            after = store.advance(key,before.revision,context,record(turn,reply))
            return dict(session=after.public(), reply=reply)

    @router.post("/reset", summary="清空当前上下文和历史记录")
    def reset(form:Revision, key=Depends(token)):
        return store.advance(key,form.revision,{},None).public()

    @router.delete("/current", status_code=204, summary="删除会话并使凭证失效")
    def end(key=Depends(token)):
        store.delete(key)
        return Response(status_code=204)

    app.include_router(router)
