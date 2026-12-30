"""Session credentials are sent as bearer headers, never in URLs."""
from contextlib import asynccontextmanager, suppress
from copy import deepcopy

import asyncio
import sqlite3
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

import caac_source_graph as sg
from .dialogue import interrupted, transition
from .resilience import Expired
from .facts import Turn
from .sessions import SessionError, Sessions, token_key


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)


def passage(body, pos):
    """Show a complete nearby phrase when possible, preserving the original character offset."""
    delimiters = "，。；！\n　"
    lo = max(body.rfind(d,0,pos) for d in delimiters) + 1
    hi = next((i+1 for i in range(pos,len(body)) if body[i] in delimiters),len(body))
    left = max(lo,pos-28)
    right = min(hi,pos+38)
    prefix, suffix = ("…" if left>lo else ""), ("…" if right<hi else "")
    return dict(position=pos, fragment=prefix+body[left:right]+suffix, offset=pos-left+len(prefix))


def record(turn, reply):
    """Minimal UI history. Never persist complete model, retrieval or prompt payloads."""
    item = dict(revision=turn.revision+1, message=turn.message)
    if turn.facts:
        item["submitted_facts"] = turn.facts
    if turn.action!="auto":
        item["submitted_action"] = turn.action
    if turn.ref:
        item["submitted_ref"] = turn.ref
    if "agent" in reply:
        a = reply["agent"]
        item["agent"] = {k:a[k] for k in ("request_id","release_id","as_of","mode","elapsed_ms",
                                          "stop","graph_hops","validity")}
        item["agent"]["tools"] = [
            {k:e[k] for k in ("order","tool","by","status","backend","elapsed_ms","count","roles","proofs",
                              "hops","max_hops","queries","guard","vector_count","keyword_count","overlap",
                              "guard_detail","diagnostic","replaces","entity_matches","candidate_ids","error","degraded")
                             if k in e} for e in a["tools"]]
        item["agent"]["fallback"] = bool(a["planner_errors"])
        if "inference" in a:
            item["agent"]["inference"] = a["inference"]
    for k in ("answer","status","action","comparison","missing","model_mode","degraded","choices","route",
              "search","link_release","coverage","decision","clarification","unanswered","candidate_only","interrupted_tool",
              "interrupted_ms","document_info","source_variants","breakdown"):
        if k in reply:
            item[k] = reply[k]
    item["citations"] = []
    labels = {}
    for c in reply["citations"]:
        row = reply["sources"][c["ref"]]
        labels[c["unit_id"]] = f'{c["ref"]} {c["label"]}'
        quote = {k:c[k] for k in ("ref","unit_id","title","label","focus","url","origin","start","end")}
        quote.update({k:row[k] for k in ("doc_version_id","body_sha256","file_sha256")})
        quote["flags"] = row.get("flags",[])
        item["citations"].append(quote)
    item["paths"] = []
    for path in reply["paths"]:
        links = [dict(relation=step["relation"],target=labels.get(step["target"],step["target"]))
                 for step in path["steps"]]
        trail = dict(source=path["source"], start=labels[path["unit_id"]], steps=links)
        if path["source"]=="neo4j_cross":
            trail["option"] = path.get("option",1)
            for step,link in zip(path["steps"],links,strict=True):
                link.update({k:step[k] for k in ("rule","reason","conditions","qualifier","assertion")})
                # Keep offsets only. The client derives excerpts from the verified citation.
                link["evidence"] = [dict(ref=p["ref"],role=p["role"],start=p["span"][0],end=p["span"][1],
                                         evidence_id=p["evidence_id"])
                                    for p in step["evidence"]]
            trail.update(review=path["review"])
        if path["source"] == "neo4j":
            pos = path["focus_start"]
            body = next(c["text"] for c in reply["citations"] if c["unit_id"] == path["unit_id"])
            trail.update(passage(body,pos))
        item["paths"].append(trail)
    return item


def history_source(sources, session, revision, ref):
    """Resolve the historical reference at its own turn, even if E1 has since been reused."""
    found = [c for turn in session.history if turn["revision"] == revision
             for c in turn["citations"] if c["ref"] == ref]
    if len(found) != 1:
        raise HTTPException(404, "该轮没有这条引用，或记录已移出会话。")
    c = found[0]
    try:
        row = sources.clause(c["unit_id"])
        if any(row[k] != c[k] for k in ("unit_id","doc_version_id","body_sha256","file_sha256")):
            raise HTTPException(409, "历史引用的资料版本已变化。")
        sg.span(row["span"][2],c["start"],c["end"],c["focus"])
    except (sg.Invalid, OSError, KeyError):
        raise HTTPException(409, "历史引文核对失败，请重新检索。") from None
    return dict(source=row, start=c["start"], end=c["end"], focus=c["focus"])


def mount(app, sources, path, runtime, live, run):
    store = Sessions(sources.release, path)
    bearer = HTTPBearer(auto_error=False)

    async def expire():
        while True:
            await asyncio.sleep(60)
            try:
                await asyncio.to_thread(store.purge)
            except sqlite3.Error:
                runtime.count("session_error")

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

    @app.exception_handler(sqlite3.Error)
    async def db_failure(_, exc):
        runtime.count("session_error")
        return JSONResponse(status_code=503,content={"detail":"会话存储暂时不可用，请稍后核对记录。"},
                            headers={"Retry-After":"2","Cache-Control":"no-store"})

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

    @router.get("/turns/{revision}/sources/{ref}", summary="按历史轮次回查当时的依据")
    def history(revision:int, ref:str, key=Depends(token)):
        return history_source(sources, store.read(key), revision, ref)

    @router.post("/turns", summary="提问、补充条件、追问或回查引用")
    def respond(turn:Turn, key=Depends(token)):
        with runtime.admit(token_key(key),online=live) as budget:
            before = store.read(key,turn.revision)

            def agent(request,**ctx):
                budget.check()
                return run(request,budget=budget,as_of=before.as_of,**ctx)

            def read_only():
                # The timeout path keeps the last committed context even if a
                # stalled handler has started constructing an updated frame.
                context, reply = transition(sources,deepcopy(before.context),turn,agent,agent=agent)
                return context,reply,record(turn,reply)

            try:
                context,reply,item = budget.execute(read_only)
            except Exception as exc:
                code,tool = "service_error",None
                if isinstance(exc,Expired):
                    tool = exc.tool
                    code = "tool_timeout" if tool else "turn_timeout"
                runtime.count(code)
                context,reply = interrupted(before.context,turn,code,tool)
                reply["interrupted_ms"] = budget.elapsed_ms()
                item = record(turn,reply)
            # The worker has no authority to write. Reset/delete still win a revision race.
            after = store.advance(key,before.revision,context,item)
            runtime.count("decision_"+reply["decision"]["action"])
            return dict(session=after.public(), reply=reply)

    @router.post("/reset", summary="清空当前上下文和历史记录")
    def reset(form:Revision, key=Depends(token)):
        return store.advance(key,form.revision,{},None).public()

    @router.delete("/current", status_code=204, summary="删除会话并使凭证失效")
    def end(key=Depends(token)):
        store.delete(key)
        return Response(status_code=204)

    app.include_router(router)
