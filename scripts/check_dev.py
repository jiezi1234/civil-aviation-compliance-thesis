"""检查本地毕设开发依赖和服务连接。"""

import argparse
import json
import os
import sqlite3
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict

import chromadb
import opendataloader_pdf
from docx import Document
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langgraph.graph import END, START, StateGraph
from neo4j import GraphDatabase
from openai import APIError, OpenAI


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ProbeState(TypedDict):
    ready: bool


def check_workflow() -> None:
    app = FastAPI()

    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ready": True}

    with TestClient(app) as client:
        response = client.get("/health")
        response.raise_for_status()
        assert response.json() == {"ready": True}

    workflow = StateGraph(ProbeState)
    workflow.add_node("health", lambda _: {"ready": True})
    workflow.add_edge(START, "health")
    workflow.add_edge("health", END)
    assert workflow.compile().invoke({"ready": False})["ready"]
    print(f"PASS FastAPI {version('fastapi')}; LangGraph {version('langgraph')}")


def check_local_data(directory: Path) -> None:
    with closing(sqlite3.connect(directory / "probe.sqlite3")) as connection:
        connection.execute("CREATE TABLE probe (release_id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO probe VALUES (?)", ("probe-current",))
        connection.commit()
        assert connection.execute("SELECT release_id FROM probe").fetchone() == ("probe-current",)

    chroma_path = directory / "chroma"
    index = chromadb.PersistentClient(path=str(chroma_path))
    collection = index.create_collection("development_probe", embedding_function=None)
    collection.upsert(
        ids=["current", "older"],
        documents=["外来物处置", "旧版外来物处置"],
        embeddings=[[1.0, 0.0], [1.0, 0.0]],
        metadatas=[{"release_id": "probe-current"}, {"release_id": "probe-previous"}],
    )
    result = collection.query(
        query_embeddings=[[1.0, 0.0]],
        n_results=2,
        where={"release_id": "probe-current"},
    )
    assert result["ids"] == [["current"]]
    assert (chroma_path / "chroma.sqlite3").is_file()
    print(f"PASS SQLite {sqlite3.sqlite_version}; Chroma {version('chromadb')} persistent+filter")

    sample = directory / "probe.docx"
    document = Document()
    document.add_paragraph("第一条 外来物处置")
    document.save(sample)
    assert Document(sample).paragraphs[0].text == "第一条 外来物处置"
    print(f"PASS python-docx {version('python-docx')} read/write")


def check_pdf(source: Path, directory: Path) -> None:
    output = directory / "pdf"
    opendataloader_pdf.convert(
        input_path=str(source.resolve(strict=True)),
        output_dir=str(output),
        format="markdown",
        pages="1-2",
        quiet=True,
        timeout=60,
    )
    assert any(path.read_text(encoding="utf-8").strip() for path in output.glob("*.md"))
    print(f"PASS OpenDataLoader PDF {version('opendataloader-pdf')} extracted text")


def check_neo4j() -> None:
    with GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
        connection_timeout=5,
    ) as driver:
        driver.verify_connectivity()
        records, _, _ = driver.execute_query(
            "CALL dbms.components() YIELD versions, edition RETURN versions[0] AS version, edition",
            database_=os.environ["NEO4J_DATABASE"],
        )
        assert records, "Neo4j did not return server metadata"
        print(f"PASS Neo4j {records[0]['version']} {records[0]['edition']}")


def check_models() -> None:
    key = os.environ.get("DASHSCOPE_API_KEY", "")
    if not key:
        raise SystemExit("Missing DASHSCOPE_API_KEY in local .env")

    probe = {
        "name": "lookup_probe",
        "description": "Return the probe ID for the development connectivity check.",
        "parameters": {
            "type": "object",
            "properties": {"probe_id": {"type": "string"}},
            "required": ["probe_id"],
        },
    }
    dimensions = int(os.environ["EMBEDDING_DIMENSIONS"])
    try:
        with OpenAI(api_key=key, base_url=os.environ["DASHSCOPE_BASE_URL"], timeout=30, max_retries=0) as client:
            reply = client.chat.completions.create(
                model=os.environ["CHAT_MODEL"],
                messages=[{"role": "user", "content": "Call lookup_probe with probe_id 'fod-dev'."}],
                tools=[{"type": "function", "function": probe}],
                tool_choice={"type": "function", "function": {"name": "lookup_probe"}},
                extra_body={"enable_thinking": False},
            )
            calls = reply.choices[0].message.tool_calls if reply.choices else None
            assert calls and calls[0].type == "function"
            assert calls[0].function.name == "lookup_probe"
            assert json.loads(calls[0].function.arguments) == {"probe_id": "fod-dev"}
            vectors = client.embeddings.create(
                model=os.environ["EMBEDDING_MODEL"],
                input="民航外来物开发环境检查",
                dimensions=dimensions,
            )
            assert len(vectors.data[0].embedding) == dimensions
    except APIError as error:
        status = getattr(error, "status_code", "unavailable")
        raise SystemExit(f"Model API check failed: {type(error).__name__}, status={status}") from None
    print(f"PASS DashScope tool call and {dimensions}-dimension embedding")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, help="PDF file used to check the parser")
    parser.add_argument("--model", action="store_true", help="Send one tool call and one embedding request to DashScope")
    args = parser.parse_args()
    load_dotenv(PROJECT_ROOT / ".env", interpolate=False)
    check_workflow()
    with TemporaryDirectory(prefix="thesis-dev-probe-", ignore_cleanup_errors=True) as directory:
        check_local_data(Path(directory))
        if args.pdf:
            check_pdf(args.pdf, Path(directory))
    check_neo4j()
    if args.model:
        check_models()
    else:
        print("SKIP live DashScope check (use --model)")


if __name__ == "__main__":
    main()
