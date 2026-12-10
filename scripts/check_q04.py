"""Verify Q04 against the three downloaded sources and an isolated Neo4j transaction."""

import argparse
from contextlib import closing
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
import re
import sqlite3
from time import perf_counter
from uuid import uuid4

from dotenv import load_dotenv
from lxml import html
from neo4j import GraphDatabase
from openai import APIError, OpenAI


ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / ".dev" / "experiments" / "q04"
PDF_SOURCE = ROOT / ".dev" / "samples" / "fod-02.pdf"
FOD_01 = "https://xxgk.mot.gov.cn/gz/202511/t20251127_4180546.html"
FOD_02 = "https://www.caac.gov.cn/XXGK/XXGK/GFXWJ/202205/P020220523405546118006.pdf"
FOD_03 = "https://xxgk.mot.gov.cn/jigou/fgs/202207/t20220708_3660821.html"
START_ID = "FOD-01@2025-5:A76"
FORM_ID = "FOD-02@2022-10:A28"
DEADLINE_ID = "FOD-03@2022-18:A14"
CHANNEL_ID = "FOD-03@2022-18:A17"
REFERENCE_PATH = [START_ID, FORM_ID, DEADLINE_ID]
QUESTION = (
    "境内运输机场已确认航空器受到外来物损伤，符合报告标准且已判定为紧急事件。"
    "谁上传签字确认表？事发相关单位先用什么方式向谁报告，填报期限从何时起算、是多少小时？"
)
PATH_QUERY = """
MATCH p = (s:Q04ProbeClause {probe_id: $probe_id, clause_id: $start_id})
    -[:REFINES_PROCEDURE|SPECIFIES_DEADLINE*1..2]->(:Q04ProbeClause)
WHERE length(p) <= $max_hops
  AND all(n IN nodes(p) WHERE n.probe_id = $probe_id
      AND single(m IN nodes(p) WHERE m = n))
  AND all(r IN relationships(p) WHERE r.probe_id = $probe_id)
RETURN [n IN nodes(p) | n.clause_id] AS clauses,
       [r IN relationships(p) | {relation_type: type(r), evidence_ids: r.evidence_ids}] AS steps
ORDER BY length(p), clauses
LIMIT 10
"""


def paragraphs(path: Path) -> list[str]:
    tree = html.fromstring(path.read_text(encoding="utf-8-sig"))
    return [" ".join(node.text_content().split()) for node in tree.xpath("//p")]


def article(lines: list[str], heading: str, next_heading: str) -> str:
    start = next(i for i, line in enumerate(lines) if line.startswith(heading))
    stop = next(i for i in range(start + 1, len(lines)) if lines[i].startswith(next_heading))
    return "\n".join(line for line in lines[start:stop] if line and not re.match(r"^第[一二三四五六七八九十]+[章节]", line))


def load_articles() -> list[dict]:
    first = SOURCE_DIR / "fod-01.html"
    third = SOURCE_DIR / "fod-03.html"
    texts = paragraphs(third)
    reissued = texts[texts.index("民用航空安全信息管理规定") + 1:]
    pdf = (SOURCE_DIR / "fod-02.md").read_text(encoding="utf-8-sig")
    pdf_article = re.search(r"(?ms)^第二十八条.*?(?=^第二十九条)", pdf)
    if not pdf_article:
        raise ValueError("The extracted PDF is missing article 28")
    pdf_body = re.sub(r"\s+", "", unescape(pdf_article.group()))
    rows = [
        (START_ID, FOD_01, "第76条", first, article(paragraphs(first), "第七十六条", "第七十七条")),
        (FORM_ID, FOD_02 + "#page=12", "第28条｜PDF第12页｜印刷页11", PDF_SOURCE, pdf_body),
        (DEADLINE_ID, FOD_03, "重公布正文第14条", third, article(reissued, "第十四条", "第十五条")),
        (CHANNEL_ID, FOD_03, "重公布正文第17条", third, article(reissued, "第十七条", "第十八条")),
    ]
    anchors = (
        ("符合报告标准", "报告民航行政机关"),
        ("机场管理机构上传签字的《确认表》", "规定的时限"),
        ("事发地监管局", "事件发生后12小时内", "通过电话"),
        ("中国民用航空安全信息系统",),
    )
    records = []
    for (identifier, url, locator, source, body), required in zip(rows, anchors, strict=True):
        if not all(fragment in body for fragment in required):
            raise ValueError(f"Required text is missing for {identifier}")
        records.append(
            {
                "evidence_id": identifier + ":body",
                "clause_version_id": identifier,
                "url": url,
                "locator": locator,
                "source_sha256": sha256(source.read_bytes()).hexdigest(),
                "body_sha256": sha256(body.encode()).hexdigest(),
                "body": body,
            }
        )
    return records


def check_graph(records: list[dict]) -> dict:
    probe_id = uuid4().hex
    with GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
        connection_timeout=5,
    ) as driver, driver.session(database=os.environ["NEO4J_DATABASE"]) as session:
        with session.begin_transaction(timeout=15) as transaction:
            transaction.run(
                "UNWIND $ids AS id CREATE (:Q04ProbeClause {probe_id:$probe_id, clause_id:id})",
                ids=[row["clause_version_id"] for row in records],
                probe_id=probe_id,
            ).consume()
            transaction.run(
                """
                MATCH (a:Q04ProbeClause {probe_id:$probe_id,clause_id:$start}),
                      (b:Q04ProbeClause {probe_id:$probe_id,clause_id:$middle}),
                      (c:Q04ProbeClause {probe_id:$probe_id,clause_id:$end})
                CREATE (a)-[:REFINES_PROCEDURE {probe_id:$probe_id,evidence_ids:$first}]->(b),
                       (b)-[:SPECIFIES_DEADLINE {probe_id:$probe_id,evidence_ids:$second}]->(c)
                """,
                probe_id=probe_id,
                start=START_ID,
                middle=FORM_ID,
                end=DEADLINE_ID,
                first=[START_ID + ":body", FORM_ID + ":body"],
                second=[FORM_ID + ":body", DEADLINE_ID + ":body"],
            ).consume()
            results = {}
            for depth in (1, 2):
                begin = perf_counter()
                paths = transaction.run(PATH_QUERY, probe_id=probe_id, start_id=START_ID, max_hops=depth).data()
                results[str(depth)] = {"paths": paths, "elapsed_ms": round((perf_counter() - begin) * 1000, 2)}
            transaction.rollback()
    if [item["clauses"] for item in results["1"]["paths"]] != [REFERENCE_PATH[:2]]:
        raise AssertionError("One-hop query returned unexpected clauses")
    if [item["clauses"] for item in results["2"]["paths"]] != [REFERENCE_PATH[:2], REFERENCE_PATH]:
        raise AssertionError("Two-hop query did not return the reference path")
    return results


def verify_evidence(records: list[dict], path: dict) -> list[dict]:
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE evidence (id TEXT PRIMARY KEY, record TEXT NOT NULL)")
        connection.executemany(
            "INSERT INTO evidence VALUES (?, ?)",
            [(row["evidence_id"], json.dumps(row, ensure_ascii=False)) for row in records],
        )
        steps = []
        for index, step in enumerate(path["steps"]):
            found = []
            for evidence_id in step["evidence_ids"]:
                stored = connection.execute("SELECT record FROM evidence WHERE id = ?", (evidence_id,)).fetchone()
                if stored is None:
                    raise AssertionError(f"Evidence ID could not be resolved: {evidence_id}")
                row = json.loads(stored[0])
                if sha256(row["body"].encode()).hexdigest() != row["body_sha256"]:
                    raise AssertionError("Stored body did not match the extracted source")
                found.append(row["clause_version_id"])
            if found != REFERENCE_PATH[index:index + 2]:
                raise AssertionError("Path edge did not resolve to both source clauses")
            steps.append({"step": index + 1, "relation_type": step["relation_type"], "resolved": found})
    return steps


def model_evidence(records: list[dict], focus: bool) -> list[dict]:
    evidence = [{key: row[key] for key in ("clause_version_id", "locator", "body")} for row in records]
    if focus:
        form = next(row for row in evidence if row["clause_version_id"] == FORM_ID)
        # Q04 的诊断仅保留第 28 条中针对签字确认表的上传子句。
        start = form["body"].index("并由")
        stop = form["body"].index("。", start) + 1
        form["body"] = form["body"][start:stop]
        form["locator"] += "｜签字确认表上传子句"
    return evidence


def check_local_model(
    base_url: str, model: str, records: list[dict], path: dict, structured: bool, focus: bool
) -> dict:
    tool = {
        "type": "function",
        "function": {
            "name": "find_clause_paths",
            "description": "Retrieve the two-hop evidence path for Q04 from the provided starting clause.",
            "parameters": {
                "type": "object",
                "properties": {
                    "start_clause_version_id": {"type": "string", "enum": [START_ID]},
                    "max_hops": {"type": "integer", "enum": [2]},
                },
                "required": ["start_clause_version_id", "max_hops"],
                "additionalProperties": False,
            },
        },
    }
    trace = {
        "status": "pending", "endpoint": base_url, "model": model,
        "forced_tool": True, "structured_answer": structured, "focused_evidence": focus,
    }
    messages = [
        {"role": "system", "content": "你是民航条款核验助手。只使用检索证据回答，保留条款编号和适用条件。"},
        {"role": "user", "content": f"{QUESTION}\n先调用 find_clause_paths，起点 {START_ID}，深度 2。"},
    ]
    started = perf_counter()
    try:
        with OpenAI(api_key="local-q04", base_url=base_url, timeout=90, max_retries=0) as client:
            first = client.chat.completions.create(
                model=model, messages=messages, tools=[tool], tool_choice="required",
                temperature=0, max_tokens=128, extra_body={"chat_template_kwargs": {"enable_thinking": False}},
            )
            message = first.choices[0].message
            calls = message.tool_calls or []
            trace["tool_calls"] = [call.model_dump(exclude_none=True) for call in calls]
            expected_args = {"start_clause_version_id": START_ID, "max_hops": 2}
            if len(calls) != 1 or calls[0].type != "function" or calls[0].function.name != "find_clause_paths":
                trace.update(status="unexpected_tool", raw_content=message.content)
                return trace
            if json.loads(calls[0].function.arguments) != expected_args:
                trace.update(status="unexpected_arguments", raw_content=message.content)
                return trace
            messages.append(
                {"role": "assistant", "content": message.content or "", "tool_calls": trace["tool_calls"]}
            )
            messages.append(
                {"role": "tool", "tool_call_id": calls[0].id,
                 "content": json.dumps({"path": path, "evidence": model_evidence(records, focus)}, ensure_ascii=False)}
            )
            instruction = "根据原问题与工具证据，简洁用中文回答并列出相关条款。"
            answer_options = {}
            if structured:
                instruction = (
                    "仅依据工具中的原文，按境内紧急事件情形输出 JSON。"
                    "逐项填写 confirm_form_uploader（签字确认表上传主体）、"
                    "phone_recipient（立即电话报告的对象）、"
                    "filing_hours（境内时限小时数，整数）、"
                    "deadline_anchor（从何时起算）、citations（适用条款版本ID列表）。"
                )
                answer_options["response_format"] = {"type": "json_object"}
            messages.append({"role": "user", "content": instruction})
            second = client.chat.completions.create(
                model=model, messages=messages, tools=[tool], tool_choice="none",
                temperature=0, max_tokens=280, extra_body={"chat_template_kwargs": {"enable_thinking": False}},
                **answer_options,
            )
            trace.update(status="returned", answer=second.choices[0].message.content,
                         finish_reason=second.choices[0].finish_reason)
    except APIError as error:
        trace.update(status="api_error", error=type(error).__name__, http_status=getattr(error, "status_code", None))
    except (IndexError, json.JSONDecodeError) as error:
        trace.update(status="invalid_response", error=type(error).__name__)
    finally:
        trace["elapsed_ms"] = round((perf_counter() - started) * 1000, 2)
    return trace


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-model-url", help="OpenAI-compatible base URL for the local model probe")
    parser.add_argument("--model", default="qwen3-0.6b-q8_0")
    parser.add_argument("--structured-answer", action="store_true", help="Request field-by-field model output")
    parser.add_argument("--focus-evidence", action="store_true", help="Isolate the Q04 signature-upload subclause")
    parser.add_argument("--output", type=Path, default=SOURCE_DIR / "result.json")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env", interpolate=False)

    sources = load_articles()
    graph = check_graph(sources)
    full_path = graph["2"]["paths"][-1]
    report = {
        "query": graph,
        "evidence": verify_evidence(sources, full_path),
        "sources": [{key: value for key, value in row.items() if key != "body"} for row in sources],
        "dashscope_status": "not_run" if os.getenv("DASHSCOPE_API_KEY") else "missing_key",
    }
    if args.local_model_url:
        report["local_model"] = check_local_model(
            args.local_model_url, args.model, sources, full_path, args.structured_answer, args.focus_evidence
        )
    destination = args.output
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"PASS 1-hop and 2-hop Neo4j queries; {len(report['evidence'])} edges traced")
    if "local_model" in report:
        print(f"Local model status: {report['local_model']['status']}")
    print(destination)


if __name__ == "__main__":
    main()
