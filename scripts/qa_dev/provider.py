"""Bounded model access. Only the fixed public demo and its index can persist responses."""
import json
import math
import os
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from caac_source_graph import digest, pack, ensure
from .corpus import WORK, MODEL, WIDTH

CHAT = "qwen-plus"


class ProviderError(Exception):
    pass


def check_vectors(rows, n):
    ensure(isinstance(rows, list) and len(rows) == n, "Missing embeddings")
    for xs in rows:
        ensure(len(xs) == WIDTH and all(math.isfinite(x) for x in xs) and any(xs), "Invalid embedding")


class Models:
    def __init__(self, settings, live=False, cache=False, limit=30, root=WORK):
        self.settings = settings
        self.live, self.cache, self.limit = live, cache, limit
        self.root = root / "responses"
        self.calls = []
        self.client = None

    def close(self):
        if self.client:
            self.client.close()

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
        if sum(not e["cached"] for e in self.calls) >= self.limit:
            raise ProviderError("call_limit")
        log = dict(stage=stage, cached=False, usage=None, request=key)
        self.calls.append(log)
        if not self.client:
            from openai import OpenAI
            c = self.settings
            url = c.get("DASHSCOPE_BASE_URL","")
            target = urlsplit(url)
            if (target.scheme != "https" or target.hostname != "dashscope.aliyuncs.com"
                    or not c.get("DASHSCOPE_API_KEY")):
                raise ProviderError("unconfigured")
            self.client = OpenAI(api_key=c["DASHSCOPE_API_KEY"],base_url=url,timeout=30,max_retries=0)
        try:
            if stage == "embedding":
                reply = self.client.embeddings.create(**args)
                rows = sorted(reply.data, key=lambda x:x.index)
                ensure([v.index for v in rows]==list(range(len(args["input"]))), "Embedding order")
                value = [v.embedding for v in rows]
                check_vectors(value, len(args["input"]))
            elif stage=="agent":
                reply = self.client.chat.completions.create(**args)
                choice = reply.choices[0]
                calls = choice.message.tool_calls or []
                # The planner can only propose a function. Free text never becomes evidence.
                if (choice.finish_reason not in {"stop","tool_calls"} or len(calls)!=1
                        or calls[0].type!="function"):
                    raise ProviderError("expected_one_tool")
                function = calls[0].function
                if not function.arguments or len(function.arguments)>4096:
                    raise ProviderError("invalid_tool_arguments")
                value = dict(name=function.name,arguments=json.loads(function.arguments))
                if not isinstance(value["arguments"],dict):
                    raise ProviderError("invalid_tool_arguments")
            else:
                reply = self.client.chat.completions.create(**args)
                ensure(reply.choices[0].finish_reason=="stop", "Incomplete response")
                value = json.loads(reply.choices[0].message.content)
                ensure(isinstance(value, dict), "Bad response")
            log["usage"] = reply.usage.model_dump(exclude_none=True) if reply.usage else {}
        except ProviderError:
            raise
        except Exception as exc:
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

    def chat(self, stage, instruction, data):
        messages = [{"role":"system","content":instruction},{"role":"user","content":pack(data)}]
        return self._request(stage,dict(model=CHAT,temperature=0,max_tokens=650,
                    extra_body={"enable_thinking":False}, response_format={"type":"json_object"},
                    messages=messages))

    def decide(self, messages, tools):
        """One real function call at a time. A cached decision is revalidated like a live one."""
        return self._request("agent",dict(model=CHAT,temperature=0,max_tokens=480,
                             extra_body={"enable_thinking":False},messages=messages,
                             tools=tools,tool_choice="auto"))
