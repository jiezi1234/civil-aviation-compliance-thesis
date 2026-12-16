"""Plan prompt tasks offline. --live sends only the pinned public development cases."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ROOT = Path(__file__).resolve().parents[1]
KG = ROOT / "docs/思路总结/知识图谱/附件"
DATA = ROOT / "data/caac"
PLAN = DATA / "input-plan-v1/开发输入计划.jsonl"
SAMPLES = KG / "04-试抽取开发样本.jsonl"
OUT = DATA / "prompt-pilot-v1"
TEMPLATES = KG / "06-分任务抽取提示词-v0.2.json"
PROMPT = json.loads(TEMPLATES.read_text(encoding="utf8"))
BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
PLAN_SHA = "3637e196a616af8dac32bf48ce8eba742eb1447b143b307fe136c172f81eb339"
SAMPLE_SHA = "38975fcc38115e66eafc65a8642822de79dcade9c86f1559d8227ecc0577a0f2"
CUES = re.compile(r"应当|不得|必须|可以|禁止|除外|或者|分别|但[是]?|罚款|并处|"
                  r"\d+\s*(?:个)?(?:工作日|日|小时|个月|年|万元|元)")
COMPLEX = re.compile(r"分别|并由|或者|除外|除非|但是|违反|罚款|废止|修订|取代|"
                     r"另有规定|以下简称|保存期|[；;]|应当.*应当|需要.*需要")
LISTS = ("actors","recipients","materials","conditions","exceptions","times","qualifiers")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Anchor(Strict):
    target: str
    kind: Literal["要求","后果","定义","范围","引用","版本","其他"]
    focus: str = Field(min_length=1)
    quote: str = Field(min_length=1)


class Fact(Anchor):
    actors: list[str]
    recipients: list[str]
    materials: list[str]
    conditions: list[str]
    exceptions: list[str]
    times: list[str]
    qualifiers: list[str]
    uncertain: str


class Anchors(Strict):
    facts: list[Anchor]


class Facts(Strict):
    facts: list[Fact]


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def load_jobs():
    if sha(PLAN.read_bytes()) != PLAN_SHA or sha(SAMPLES.read_bytes()) != SAMPLE_SHA:
        raise ValueError("Development inputs changed. Revalidate and pin before sending.")
    rows = [json.loads(s) for s in SAMPLES.read_text(encoding="utf8").splitlines()]
    ids = {x["unit_id"]:x["sample_id"] for x in rows}
    jobs = [json.loads(s) for s in PLAN.read_text(encoding="utf8").splitlines()]
    with closing(sqlite3.connect((DATA / "articles-v1-2026-12-15/corpus.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        for j in jobs:
            for s in j["targets"] + j["context_only"]:
                t, = db.execute("SELECT body_text FROM units WHERE unit_id=?",(s["unit_id"],)).fetchone()
                if t[s["start"]:s["end"]] != s["text"] or ("body_sha256" in s and sha(t.encode()) != s["body_sha256"]):
                    raise ValueError("Source mismatch")
    return jobs, ids


def route(job):
    if job["review"]:
        return "hold"
    if job["mode"] == "split" or job["context_only"] or job["stage2_hints"]:
        return "split"
    for s in job["targets"]:
        t = s["text"]
        if len(t) > 120 or COMPLEX.search(t) or len(CUES.findall(t)) >= 3:
            return "split"
    return "direct"


def targets(job):
    return {f"T{i}":s for i,s in enumerate(job["targets"],1)}


def messages(job, step, **extra):
    shape = "anchor_shape" if step=="split" else "fact_shape"
    prompt = [PROMPT["common"], PROMPT[step]]
    if step!="split":
        prompt.append(PROMPT["fields"])
    prompt.append("JSON 格式示意 " + json.dumps(PROMPT[shape],ensure_ascii=False))
    payload = dict(targets=[dict(target=k, title=s["title"], label=s["label"], text=s["text"],
                                cues=CUES.findall(s["text"])) for k,s in targets(job).items()],
                   context_only=[dict(role=s["role"],text=s["text"]) for s in job["context_only"]],**extra)
    return [{"role":"system","content":"\n".join(prompt)},
            {"role":"user","content":json.dumps(payload,ensure_ascii=False)}]


def parse(job, text, step, anchors=None):
    """Fields are candidate spans, not graph assertions. Never trust model offsets."""
    schema = Anchors if step=="split" else Facts
    try:
        items = schema.model_validate_json(text).facts
    except (ValidationError, TypeError):
        return [], ["invalid_json_schema"]
    src = targets(job)
    results, issues, seen = [], [], set()
    if anchors is not None:
        got = [r.model_dump(include=set(Anchor.model_fields)) for r in items]
        if anchors != got:
            issues.append("anchor_changed")
    for i, item in enumerate(items):
        k, q = item.target, item.quote
        data = item.model_dump()
        results.append(data)
        if k not in src:
            issues.append(f"{i}:unknown_target")
            continue
        segment = src[k]
        key = (k,item.kind,item.focus,q)
        if key in seen:
            issues.append(f"{i}:duplicate")
        seen.add(key)
        if not q.strip() or segment["text"].count(q)!=1:
            issues.append(f"{i}:quote_missing_or_ambiguous")
            continue
        start = segment["start"]+segment["text"].index(q)
        data["source_span"] = dict(unit_id=segment["unit_id"], start=start, end=start+len(q),
                                   body_sha256=segment["body_sha256"])
        if not item.focus.strip() or item.focus not in q:
            issues.append(f"{i}:focus")
        elif item.kind in ("要求","后果") and (len(item.focus)>10 or re.search(r"[，。；…]",item.focus)):
            issues.append(f"{i}:focus_not_verb")
        if isinstance(item, Fact):
            for name in LISTS:
                if any(not v.strip() or v not in q for v in data[name]):
                    issues.append(f"{i}:{name}_not_in_quote")
            if item.uncertain.strip():
                issues.append(f"{i}:uncertain")
            if item.kind in ("要求","后果") and not item.actors:
                issues.append(f"{i}:actor_unspecified")
            if "并由" in q and len(item.actors)>1:
                issues.append(f"{i}:actor_scope")
            if item.focus and q.count(item.focus)==1:
                clauses = re.split(r"[；。]|，(?=并由|另由|改由)", q)
                clause = next((v for v in clauses if item.focus in v), q)
                if any(time_phrase not in clause for time_phrase in item.times):
                    issues.append(f"{i}:check_time_scope")
    for k in src:
        if not any(r.target==k for r in items):
            issues.append(k+":no_facts")
    return results, issues


def stripped(items):
    return [{k:v for k,v in row.items() if k!="source_span"} for row in items]


def audit_final(job, record):
    """Keep the model rounds intact. Repair only literals verifiable in the target."""
    if record["job_id"] != job["job_id"] or not record["rounds"]:
        raise ValueError("Job and response do not match")
    last = record["rounds"][-1]
    facts = deepcopy(stripped(last["items"]))
    corrections = []
    for i, fact in enumerate(facts):
        q = fact["quote"]
        for name in list(fact["recipients"]):
            # Require explicit channel phrasing, not just the word 'system'.
            pattern = r'(?:通过|使用|向)[“「]?' + re.escape(name) + r'[”」]?(?:上报|报送|提交)'
            if name.endswith("信息系统") and re.search(pattern, q):
                fact["recipients"].remove(name)
                if name not in fact["qualifiers"]:
                    fact["qualifiers"].append(name)
                corrections.append(dict(index=i, channel=name, rule="system_channel"))
        for group in ("conditions","exceptions"):
            values = fact[group]
            if len(values)==3 and values[1] in ("或者","并且","或","且"):
                phrase = "".join(values)
                if phrase in q:
                    fact[group] = [phrase]
                    corrections.append(dict(index=i, field=group, rule="contiguous_condition"))
    checked, issues = parse(job,json.dumps({"facts":facts},ensure_ascii=False),"review")
    # Never upgrade an unverified model result to an approved assertion.
    issues = sorted(set(issues + record["issues"]))
    return dict(sample_id=record["sample_id"], job_id=job["job_id"], prompt_sha256=record["prompt_sha256"],
                review_status="pending",status="needs_review" if issues else "candidate",
                items=checked, corrections=corrections, issues=issues)


def run_job(job, ask):
    first = route(job)
    record = dict(job_id=job["job_id"], route=first, rounds=[], review_status="pending")
    if first=="hold":
        return dict(record,status="needs_review",issues=job["review"])
    step, kwargs = first, {}
    while True:
        text, usage = ask(messages(job,step,**kwargs))
        items, issues = parse(job,text,step,kwargs.get("anchors"))
        record["rounds"].append(dict(step=step,items=items,issues=issues,usage=usage))
        if step=="split" and not issues:
            step, kwargs = "enrich", dict(anchors=stripped(items))
        elif issues and step!="review":
            step, kwargs = "review", dict(draft=stripped(items),issues=issues)
        else:
            record.update(status="needs_review" if issues else "candidate",issues=issues)
            return record


def pilot(requested, jobs, ids):
    import httpx
    from dotenv import dotenv_values
    from openai import APIError, OpenAI

    cfg = dotenv_values(ROOT/".env",interpolate=False)
    def get(k):
        return os.environ.get(k) or cfg.get(k) or ""
    if get("DASHSCOPE_BASE_URL").rstrip("/")!=BASE_URL or get("CHAT_MODEL")!="qwen-plus":
        raise SystemExit("Review endpoint or model selection")
    key = get("DASHSCOPE_API_KEY")
    if not key:
        raise SystemExit("Missing credential")
    [job] = [j for j in jobs if len(j["targets"])==1 and ids[j["targets"][0]["unit_id"]]==requested]
    with OpenAI(api_key=key,base_url=BASE_URL,max_retries=0,
                http_client=httpx.Client(timeout=80,trust_env=False,follow_redirects=False)) as client:
        def ask(msg):
            t=time.monotonic()
            try:
                res=client.chat.completions.create(model="qwen-plus",temperature=0,max_tokens=1800,
                    response_format={"type":"json_object"},messages=msg,extra_body={"enable_thinking":False})
            except APIError as e:
                raise SystemExit(f"API failure {type(e).__name__} {getattr(e,'status_code','')}") from None
            usage=dict(seconds=round(time.monotonic()-t,2),input=res.usage.prompt_tokens,
                       output=res.usage.completion_tokens,finish=res.choices[0].finish_reason)
            raw=res.choices[0].message.content or ""
            if key in raw:
                raise SystemExit("Unexpected response")
            return raw,usage
        record=run_job(job,ask)
    record.update(model="qwen-plus",prompt_sha256=sha(TEMPLATES.read_bytes()),sample_id=requested)
    path=OUT/(requested+"-v"+PROMPT["version"]+".json")
    if path.exists():
        path=OUT/f"{requested}-{time.time_ns()}.json"
    with path.open("x",encoding="utf8",newline="\n") as f:
        json.dump(record,f,ensure_ascii=False,indent=2)
    save_audit(path,job)
    print(path.name,record["status"])
    for s in record["rounds"]:
        print(s["step"],len(s["items"]),s["issues"],s["usage"])


def save_audit(path,job):
    record=json.loads(path.read_text(encoding="utf8"))
    checked=audit_final(job,record)
    checked["input_sha256"]=sha(path.read_bytes())
    dest=path.with_suffix(".checked.json")
    dest.write_bytes((json.dumps(checked,ensure_ascii=False,indent=2)+"\n").encode())


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    mode=ap.add_mutually_exclusive_group()
    mode.add_argument("--live",choices=("D32","D21"),help="Billable. One sample, at most 3 chat requests.")
    mode.add_argument("--recheck",action="store_true",help="Recheck saved pilot responses offline.")
    args=ap.parse_args()
    jobs, ids=load_jobs()
    OUT.mkdir(exist_ok=True)
    manifest=[dict(job_id=j["job_id"],samples=[ids[s["unit_id"]] for s in j["targets"]],mode=j["mode"],
                   route=route(j),target_ranges=[[s["start"],s["end"]] for s in j["targets"]]) for j in jobs]
    (OUT/"开发任务分流.json").write_bytes((json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode())
    print(dict(Counter(x["route"] for x in manifest)),flush=True)
    if args.live:
        pilot(args.live,jobs,ids)
    if args.recheck:
        for path in sorted(OUT.glob("D*.json")):
            if path.name.endswith(".checked.json"):
                continue
            r=json.loads(path.read_text(encoding="utf8"))
            [job]=[j for j in jobs if j["job_id"]==r["job_id"] and ids[j["targets"][0]["unit_id"]]==r["sample_id"]]
            save_audit(path,job)


if __name__=="__main__":
    main()
