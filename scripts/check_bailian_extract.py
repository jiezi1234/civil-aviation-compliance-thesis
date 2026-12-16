"""Single public D22 probe for the project's Bailian chat interface. Offline by default."""
import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values
from openai import APIError, APIStatusError, OpenAI

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "docs/思路总结/知识图谱/附件/04-试抽取开发样本.jsonl"
ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1"


def prepare():
    config = dotenv_values(ROOT / ".env", interpolate=False)
    def setting(name):
        return os.getenv(name) or config.get(name) or ""
    if setting("DASHSCOPE_BASE_URL").rstrip("/") != ENDPOINT:
        raise SystemExit("Endpoint mismatch")
    model = setting("CHAT_MODEL")
    key = setting("DASHSCOPE_API_KEY").strip()
    if not key or not re.fullmatch(r"qwen[a-z0-9.-]+", model):
        raise SystemExit("Check DASHSCOPE_API_KEY and CHAT_MODEL")
    with SAMPLE.open(encoding="utf8") as f:
        [item] = [r for r in map(json.loads, f) if r["sample_id"] == "D22"]
    text = item["body_text"]
    if (item["unit_id"] != "caac-gfxwj-20151102_7952:F024:623c171188fc:U00028"
            or hashlib.sha256(text.encode()).hexdigest() != "576748736e94444800a1b30cf5791a9126ed4720da5dd32b31155ec76ab8e799"):
        raise SystemExit("D22 changed. Check the source before sending.")
    return key, model, text


def verify(response, text):
    data = json.loads(response)
    facts = data["facts"]
    pairs = set()
    for f in facts:
        quote = f["quote"]
        if not quote or text.count(quote) != 1:
            return False
        fields = [f[k] for k in ("actor", "action", "time")]
        if not all(v and v in quote for v in fields):
            return False
        pairs.add(tuple(v.replace(" ", "") for v in fields))
    return len(facts) == 2 and pairs == {
        ("空运企业", "报送", "航季换季前60日"),
        ("民航总局", "发布", "换季前30日"),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--live", action="store_true", help="Send one public article; may incur charges.")
    args = ap.parse_args()
    key, model, text = prepare()
    print("D22 ready", model, "chars", len(text), flush=True)
    if not args.live:
        print("Configuration verified offline")
        return
    prompt = (
        '从用户给出的公开条文中，逐项提取明确写有办理时间的动作。仅输出 JSON 对象，'
        '格式为 {"facts":[{"actor":"执行主体原称","action":"动作动词","time":"完整时间短语","quote":"连续证据原句"}]}。'
        '每个动作单独一项，执行主体不含接收方。action 只取动词，不带宾语。'
        'time 从起算事件开始保留至时间单位。四个字段都必须是原文的连续子串，保留空格。'
        'quote 覆盖该项主体、动作及时间，尽量短。不要生成解释或猜测。'
    )
    start = time.monotonic()
    try:
        with OpenAI(api_key=key, base_url=ENDPOINT, max_retries=0, timeout=45,
                    http_client=httpx.Client(timeout=45, follow_redirects=False, trust_env=False)) as client:
            res = client.chat.completions.create(
                model=model, temperature=0, max_tokens=450,
                messages=[{"role":"system","content":prompt},{"role":"user","content":text}],
                response_format={"type":"json_object"}, extra_body={"enable_thinking":False})
    except APIStatusError as exc:
        code = str(exc.code or "")
        print("HTTP", exc.status_code, code if re.fullmatch(r"[a-zA-Z0-9._]{1,60}",code) else "")
        raise SystemExit(2)
    except APIError as exc:
        print("API failure", type(exc).__name__, type(exc.__cause__).__name__)
        raise SystemExit(2)
    print("Response received. Elapsed seconds", round(time.monotonic()-start, 2))
    if res.usage:
        print("Tokens in/out", res.usage.prompt_tokens, res.usage.completion_tokens)
    try:
        value = res.choices[0].message.content
        ok = verify(value, text)
    except (IndexError, KeyError, TypeError, ValueError, AttributeError):
        ok = False
    if not ok:
        raise SystemExit("Model returned a response but D22 field/quote validation failed.")
    print("D22 exact actor/action/time pairs and source quotes verified")


if __name__ == "__main__":
    main()
