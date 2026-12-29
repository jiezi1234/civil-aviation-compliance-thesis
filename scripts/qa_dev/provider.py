"""Bounded model access. Only the fixed public demo and its index can persist responses."""
import asyncio
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from caac_source_graph import digest, pack, ensure
from .corpus import WORK, MODEL, WIDTH

CHAT = "qwen-plus"
FLASH = "deepseek-flash"
CHAT_MODELS = {"dashscope":CHAT,"deepseek":FLASH}
FLASH_SECONDS = 15


class ProviderError(Exception):
    pass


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
    def __init__(self, settings, live=False, cache=False, limit=30, root=WORK,*,provider="dashscope"):
        self.settings = settings
        self.chat_model = CHAT_MODELS[provider]
        self.live, self.cache, self.limit = live, cache, limit
        self.root = root / "responses"
        self.calls = []
        self.client = None
        self.deepseek = None
        self.runner = None
        self.chat_timeout = False

    def close(self):
        if self.client:
            self.client.close()
        if self.runner:
            try:
                self.runner.run(self.deepseek.close())
            finally:
                self.runner.close()
                self.runner = self.deepseek = None
        elif self.deepseek:
            self.deepseek.close()

    def _client(self,stage):
        # The Chroma collection was built with the original embedding model.
        # Never send embedding credentials or request bodies to the chat endpoint.
        if stage!="embedding" and self.chat_model==FLASH:
            if not self.deepseek:
                from openai import AsyncOpenAI, DefaultAsyncHttpxClient
                self.deepseek = AsyncOpenAI(api_key=deepseek_key(self.settings),
                    base_url="https://api.deepseek.com",timeout=FLASH_SECONDS,max_retries=0,
                    http_client=DefaultAsyncHttpxClient(trust_env=False,follow_redirects=False,timeout=FLASH_SECONDS))
                self.runner = asyncio.Runner()
            return self.deepseek
        if not self.client:
            from openai import OpenAI
            c = self.settings
            url = c.get("DASHSCOPE_BASE_URL","")
            target = urlsplit(url)
            if (target.scheme != "https" or target.hostname != "dashscope.aliyuncs.com"
                    or not c.get("DASHSCOPE_API_KEY")):
                raise ProviderError("unconfigured")
            self.client = OpenAI(api_key=c["DASHSCOPE_API_KEY"],base_url=url,timeout=30,max_retries=0)
        return self.client

    def _complete(self, client, args):
        if not self.runner:
            return client.chat.completions.create(**args)

        async def request():
            # A streaming keep-alive can indefinitely restart a socket's read timer.
            # Cancel and close the in-flight request, never retry a possibly billed call.
            async with asyncio.timeout(FLASH_SECONDS):
                return await client.chat.completions.create(**args)
        return self.runner.run(request())

    def stats(self):
        """Separate a received but unusable reply from a failed network/API request."""
        online = [c for c in self.calls if not c["cached"]]
        finished = [c["stage"] for c in online if c["usage"] is not None]
        rejected = [c["stage"] for c in online if c.get("received") and c["usage"] is None]
        return dict(chat_model=self.chat_model,embedding_model=MODEL,
                    chat_stages=[s for s in finished if s!="embedding"],
                    embeddings=finished.count("embedding"),rejected_stages=rejected,
                    failed=len(online)-len(finished)-len(rejected))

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
        if stage!="embedding" and self.chat_timeout:
            raise ProviderError("chat_timeout")
        if sum(not e["cached"] for e in self.calls) >= self.limit:
            raise ProviderError("call_limit")
        log = dict(stage=stage, cached=False, usage=None, request=key)
        self.calls.append(log)
        try:
            client = self._client(stage)
            reply = client.embeddings.create(**args) if stage=="embedding" else self._complete(client,args)
            log["received"] = True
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
            log["usage"] = reply.usage.model_dump(exclude_none=True) if reply.usage else {}
        except ProviderError:
            raise
        except Exception as exc:
            if (stage!="embedding" and self.chat_model==FLASH and
                    (isinstance(exc,TimeoutError) or type(exc).__name__=="APITimeoutError")):
                self.chat_timeout = True
                raise ProviderError("chat_timeout") from None
            status = getattr(exc, "status_code", None)
            raise ProviderError(type(exc).__name__ + ("_"+str(status) if status else "")) from None
        if self.cache:
            self.root.mkdir(parents=True,exist_ok=True)
            with NamedTemporaryFile("w", dir=self.root, encoding="utf-8", delete=False) as f:
                f.write(pack(dict(request=key, value=value, usage=log["usage"], sha256=digest(pack(value)))))
            os.replace(f.name, path)
        return value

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
