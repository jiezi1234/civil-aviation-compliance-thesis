"""Bounded model access. Only the fixed public demo and its index can persist responses."""
import asyncio
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.parse import urlsplit

from caac_source_graph import digest, pack, ensure
from .answer import check_plan
from .corpus import WORK, MODEL, WIDTH

CHAT = "qwen-plus"
FLASH = "deepseek-flash"
CHAT_MODELS = {"dashscope":CHAT,"deepseek":FLASH}
FLASH_SECONDS = 15


class ProviderError(Exception):
    pass


# Only these fixed categories may leave the provider boundary. In particular
# neither upstream messages nor a string supplied by a tool enter diagnostics.
FAILURES = {"chat_timeout","embedding_timeout","rate_limited","connection_failed","provider_unavailable",
            "provider_auth","provider_error","invalid_response","chat_circuit","embedding_circuit",
            "model_budget","planner_budget","deepseek_unconfigured","unconfigured","call_limit",
            "missing_tool_call","incomplete_tool_response","multiple_tool_calls","invalid_tool_type",
            "invalid_tool_arguments","JSONDecodeError","cache_miss"}
OUTAGE = {"chat_timeout","embedding_timeout","connection_failed","provider_unavailable",
          "rate_limited","provider_auth","deepseek_unconfigured","unconfigured","provider_error"}


def reason(exc):
    return str(exc) if str(exc) in FAILURES else "provider_error"


def classify(exc, stage, received):
    if isinstance(exc, ProviderError):
        return reason(exc)
    if received:
        return "JSONDecodeError" if isinstance(exc,json.JSONDecodeError) else "invalid_response"
    from httpx import TimeoutException, TransportError
    if isinstance(exc,(TimeoutError,TimeoutException)) or type(exc).__name__=="APITimeoutError":
        return "embedding_timeout" if stage=="embedding" else "chat_timeout"
    code = getattr(exc,"status_code",None)
    if code in (401,403):
        return "provider_auth"
    if code==429:
        return "rate_limited"
    if isinstance(code,int) and code>=500:
        return "provider_unavailable"
    if isinstance(exc,TransportError) or type(exc).__name__=="APIConnectionError":
        return "connection_failed"
    return "provider_error"


def retry_delay(exc):
    """Only retry before sending or after explicit rejection with a short wait."""
    from httpx import ConnectError, ConnectTimeout
    if isinstance(exc,(ConnectTimeout,ConnectError)) or isinstance(exc.__cause__,(ConnectTimeout,ConnectError)):
        return 0.2
    if getattr(exc,"status_code",None)==429:
        headers = getattr(getattr(exc,"response",None),"headers",{})
        delay = headers.get("retry-after")
        if delay in ("0","1"):
            return max(0.2,float(delay))
    return None


def deepseek_key(settings):
    """Prefer an explicit server setting, then the SSH user's private credential file."""
    key = settings.get("DEEPSEEK_API_KEY") or os.getenv("DEEPSEEK_API_KEY")
    if not key:
        try:
            key = (Path.home()/".config"/"caac-qa"/"deepseek.key").read_text(encoding="ascii")
        except (OSError,UnicodeError):
            raise ProviderError("deepseek_unconfigured") from None
    if not key.strip():
        raise ProviderError("deepseek_unconfigured")
    return key.strip()


def check_vectors(rows, n):
    ensure(isinstance(rows, list) and len(rows) == n, "Missing embeddings")
    for xs in rows:
        ensure(len(xs) == WIDTH and all(math.isfinite(x) for x in xs) and any(xs), "Invalid embedding")


class Models:
    def __init__(self, settings, live=False, cache=False, limit=30, root=WORK,*,provider="dashscope",budget=None):
        self.settings = settings
        self.chat_model = CHAT_MODELS[provider]
        self.live, self.cache, self.limit = live, cache, limit
        self.root = root / "responses"
        self.calls = []
        self.client = None
        self.deepseek = None
        self.runner = None
        self.budget = budget
        self.steps = []
        self.blocked_chat = None
        self.async_clients = []

    def close(self):
        for client in (self.client,self.deepseek):
            if client and client not in self.async_clients:
                client.close()
        if self.runner:
            async def shutdown():
                async with asyncio.timeout(0.5):
                    await asyncio.gather(*(c.close() for c in self.async_clients))
            try:
                self.runner.run(shutdown())
            finally:
                self.runner.close()
                self.async_clients.clear()
                self.runner = self.deepseek = None
                if self.budget:
                    self.client = None

    def _async(self, key, url, seconds):
        from openai import AsyncOpenAI, DefaultAsyncHttpxClient
        client = AsyncOpenAI(api_key=key,base_url=url,timeout=seconds,max_retries=0,
                            http_client=DefaultAsyncHttpxClient(trust_env=False,follow_redirects=False,
                                                                timeout=seconds))
        self.async_clients.append(client)
        if self.runner is None:
            self.runner = asyncio.Runner()
        return client

    def _client(self,stage):
        # The Chroma collection was built with the original embedding model.
        # Never send embedding credentials or request bodies to the chat endpoint.
        if stage!="embedding" and self.chat_model==FLASH:
            if not self.deepseek:
                self.deepseek = self._async(deepseek_key(self.settings),"https://api.deepseek.com",FLASH_SECONDS)
            return self.deepseek
        if not self.client:
            from openai import OpenAI
            c = self.settings
            url = c.get("DASHSCOPE_BASE_URL","")
            target = urlsplit(url)
            if (target.scheme != "https" or target.hostname != "dashscope.aliyuncs.com"
                    or not c.get("DASHSCOPE_API_KEY")):
                raise ProviderError("unconfigured")
            # Keep batch indexing synchronous. Serving also needs a wall clock
            # deadline for embeddings, including a peer that keeps sending bytes.
            if self.budget:
                self.client = self._async(c["DASHSCOPE_API_KEY"],url,30)
            else:
                self.client = OpenAI(api_key=c["DASHSCOPE_API_KEY"],base_url=url,timeout=30,max_retries=0)
        return self.client

    def _complete(self, client, stage, args, seconds):
        create = client.embeddings.create if stage=="embedding" else client.chat.completions.create
        if client not in self.async_clients:
            return create(**args)

        async def request():
            async with asyncio.timeout(seconds):
                return await create(**args,timeout=seconds)
        return self.runner.run(request())

    def stats(self):
        """Separate a received but unusable reply from a failed network/API request."""
        online = [c for c in self.calls if not c["cached"]]
        finished = [c["stage"] for c in online if c["usage"] is not None]
        rejected = [c["stage"] for c in online if c.get("received") and c["usage"] is None]
        return dict(chat_model=self.chat_model,embedding_model=MODEL,
                    chat_stages=[s for s in finished if s!="embedding"],
                    embeddings=finished.count("embedding"),rejected_stages=rejected,
                    failed=len(online)-len(finished)-len(rejected),steps=list(self.steps))

    def _request(self, stage, args):
        key = digest(pack([stage,args]))
        path = self.root / (key + ".json")
        if self.cache and path.is_file():
            saved = json.loads(path.read_bytes())
            ensure(saved["request"]==key and saved["sha256"]==digest(pack(saved["value"])),
                   "Cached response mismatch")
            self.calls.append(dict(stage=stage, cached=True, usage=saved["usage"], request=key))
            return saved["value"]
        if not self.live:
            raise ProviderError("cache_miss")
        value, log = self._online(stage,args,key)
        if self.cache:
            self.root.mkdir(parents=True,exist_ok=True)
            with NamedTemporaryFile("w", dir=self.root, encoding="utf-8", delete=False) as f:
                f.write(pack(dict(request=key, value=value, usage=log["usage"], sha256=digest(pack(value)))))
            os.replace(f.name, path)
        return value

    @staticmethod
    def _decode(reply, stage, args):
        if stage == "embedding":
            rows = sorted(reply.data, key=lambda x:x.index)
            ensure([v.index for v in rows]==list(range(len(args["input"]))), "Embedding order")
            value = [v.embedding for v in rows]
            check_vectors(value, len(args["input"]))
        elif stage=="agent":
            if not reply.choices:
                raise ProviderError("missing_tool_call")
            choice = reply.choices[0]
            calls = choice.message.tool_calls or []
            # The planner can only propose a function. Free text never becomes evidence.
            if choice.finish_reason not in {"stop","tool_calls"}:
                raise ProviderError("incomplete_tool_response")
            if not calls:
                raise ProviderError("missing_tool_call")
            if len(calls)>1:
                raise ProviderError("multiple_tool_calls")
            if calls[0].type!="function":
                raise ProviderError("invalid_tool_type")
            function = calls[0].function
            if not function.arguments or len(function.arguments)>4096:
                raise ProviderError("invalid_tool_arguments")
            value = dict(name=function.name,arguments=json.loads(function.arguments))
            if not isinstance(value["arguments"],dict):
                raise ProviderError("invalid_tool_arguments")
        else:
            ensure(reply.choices[0].finish_reason=="stop", "Incomplete response")
            value = json.loads(reply.choices[0].message.content)
            ensure(isinstance(value, dict), "Bad response")
        return value

    def _skip(self, stage, code):
        self.steps.append(dict(stage=stage,status="skipped",reason=code,elapsed_ms=0))
        if self.budget:
            self.budget.runtime.count(stage+"_skipped")
        raise ProviderError(code)

    def _online(self, stage, args, key):
        budget = self.budget
        service = "embedding" if stage=="embedding" else "chat"
        if service=="chat" and self.blocked_chat:
            self._skip(stage,self.blocked_chat)
        if sum(not e["cached"] for e in self.calls) >= self.limit:
            self._skip(stage,"call_limit")
        cap = FLASH_SECONDS if service=="chat" and self.chat_model==FLASH else 30
        if budget:
            cap = budget.allowance(stage,cap)
            if cap < 0.1:
                self._skip(stage,"planner_budget" if stage=="agent" else "model_budget")
        end = monotonic() + cap
        circuit = budget.runtime.circuits[service] if budget else None
        generation = circuit.enter() if circuit else None
        if circuit and generation is None:
            self._skip(stage,service+"_circuit")
        failed = False
        try:
            try:
                client = self._client(stage)
            except Exception as exc:
                code = classify(exc,stage,False)
                failed = True
                self._skip(stage,code)
            for attempt in (1,2):
                start = monotonic()
                remaining = min(end-start, budget.remaining() if budget else cap)
                if remaining <= 0:
                    self._skip(stage,"model_budget")
                log = dict(stage=stage,cached=False,usage=None,request=key)
                self.calls.append(log)
                step = dict(stage=stage,status="ok",limit_ms=round(remaining*1000),attempt=attempt)
                self.steps.append(step)
                delay = None
                try:
                    reply = self._complete(client,stage,args,remaining)
                    log["received"] = True
                    value = self._decode(reply,stage,args)
                    # Validate the serving schema at the model boundary. Unsupported
                    # citations still belong to the separate source-integrity check.
                    if budget and stage=="parse":
                        check_plan(value)
                    if budget and stage=="select":
                        ensure(value.get("status") in ("found","partial","clarify","empty"),"Invalid status")
                    if budget and stage=="compare_plan":
                        ensure(value.get("single") is True or isinstance(value.get("targets"),list)
                               or isinstance(value.get("group"),str),"Invalid comparison plan")
                    if budget and stage=="compare_align":
                        ensure(value.get("conflict") is True or (
                            isinstance(value.get("items"),list) and type(value.get("complete")) is bool
                        ),"Invalid comparison evidence")
                    log["usage"] = reply.usage.model_dump(exclude_none=True) if reply.usage else {}
                    failed = False
                    return value, log
                except Exception as exc:
                    received = log.get("received",False)
                    code = classify(exc,stage,received)
                    step.update(status="rejected" if received else "failed",reason=code)
                    failed = code in OUTAGE
                    if (budget and not received and attempt==1 and not budget.retried and
                            sum(not e["cached"] for e in self.calls)<self.limit):
                        delay = retry_delay(exc)
                    if delay is None or min(end-monotonic(),budget.remaining()) < delay+1:
                        if service=="chat" and failed and (budget or code=="chat_timeout"):
                            self.blocked_chat = code
                        raise ProviderError(code) from None
                finally:
                    step["elapsed_ms"] = round((monotonic()-start)*1000,2)
                    if budget:
                        budget.runtime.count(stage+"_"+step["status"])
                # All retries debit the same stage, turn deadline and call cap.
                budget.retried = True
                step["retry_after_ms"] = round(delay*1000)
                if budget.cancelled.wait(delay):
                    self._skip(stage,"model_budget")
                budget.runtime.count("retry")
        finally:
            if circuit:
                circuit.leave(generation,failed=failed)

    def embed(self, texts):
        ensure(1<=len(texts)<=10 and all(0<len(t)<=1500 for t in texts), "Embedding input")
        rows = self._request("embedding", dict(model=MODEL, input=texts, dimensions=WIDTH,
                                               encoding_format="float"))
        check_vectors(rows,len(texts))
        return rows

    def options(self):
        return ({"thinking":{"type":"disabled"}} if self.chat_model==FLASH else {"enable_thinking":False})

    def chat(self, stage, instruction, data):
        messages = [{"role":"system","content":instruction},{"role":"user","content":pack(data)}]
        return self._request(stage,dict(model=self.chat_model,temperature=0,max_tokens=650,
                    extra_body=self.options(), response_format={"type":"json_object"},
                    messages=messages))

    def decide(self, messages, tools):
        """One real function call at a time. A cached decision is revalidated like a live one."""
        return self._request("agent",dict(model=self.chat_model,temperature=0,max_tokens=480,
                             extra_body=self.options(),messages=messages,
                             tools=tools,tool_choice="auto"))
