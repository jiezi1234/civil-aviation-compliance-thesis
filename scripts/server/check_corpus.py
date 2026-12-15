"""Read-only corpus checks. All Neo4j probe writes are rolled back by check_graph."""
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import caac_ocr
import check_q04 as q04
from caac_collect import BASE


def verify_q04():
    mapped = json.loads((BASE / "sample-check.json").read_bytes())
    evidence = []
    uri = (BASE / "corpus.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        for key in [*q04.REFERENCE_PATH, q04.CHANNEL_ID]:
            row = db.execute("SELECT * FROM evidence WHERE unit_id=?", (mapped[key],)).fetchone()
            if row is None:
                raise ValueError(f"Missing source for {key}")
            with (BASE / row["path"]).open("rb") as f:
                assert hashlib.file_digest(f, "sha256").hexdigest() == row["file_sha256"]
            body = row["body_text"]
            assert hashlib.sha256(body.encode()).hexdigest() == row["body_sha256"]
            chunks = db.execute("SELECT * FROM chunks WHERE parent_id=?", (row["unit_id"],)).fetchall()
            assert len(chunks) == (3 if key == q04.DEADLINE_ID else 1)
            for part in chunks:
                prefix = body[:part["context_end"]]
                text = body[part["evidence_start"]:part["evidence_end"]]
                assert part["search_text"] == (prefix + "\n" if prefix else "") + text
            evidence.append(dict(evidence_id=key + ":body", clause_version_id=key,
                                 body=body, body_sha256=row["body_sha256"]))
    graph = q04.check_graph(evidence)
    steps = q04.verify_evidence(evidence, graph["2"]["paths"][-1])
    assert len(steps) == 2
    print("PASS SQLite corpus: 4 original and body hashes, 6 chunks, 2 Neo4j steps")


def verify_ocr():
    # Use a known scanned PDF; never populate or overwrite the project's OCR cache.
    meta = json.loads((BASE / "crawl/caac-mhgz-20170119_41846.json").read_bytes())
    sample = BASE / meta["attachments"][0]["file"]
    with TemporaryDirectory() as tmp, caac_ocr.pymupdf.open(sample) as pdf:
        page = pdf[2]
        factor = min(2.5, 1600 / max(page.rect.width, page.rect.height))
        image = page.get_pixmap(matrix=caac_ocr.pymupdf.Matrix(factor, factor),
                                colorspace=caac_ocr.pymupdf.csGRAY)
        png = Path(tmp) / "page.png"
        image.save(png)
        result = caac_ocr.recognize_page(png)
        text = "".join(line["text"] for line in result["lines"])
        assert sum("\u4e00" <= c <= "\u9fff" for c in text) > 30
        print(f"PASS Tesseract: {len(result['lines'])} lines on one scanned page")


if __name__ == "__main__":
    load_dotenv(ROOT / ".env", interpolate=False)
    if os.environ["NEO4J_URI"] != "bolt://127.0.0.1:17687":
        raise SystemExit("Unexpected Neo4j target for the local check")
    verify_q04()
    verify_ocr()
