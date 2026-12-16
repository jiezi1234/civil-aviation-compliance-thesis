"""从列入更正清单的 PDF 按页截取原文，坐标单位为点。"""
import hashlib
import json
from pathlib import Path
import pymupdf

folder = Path(__file__).resolve().parent.parent
base = folder.parents[2] / "data" / "caac"
source = base / "2026-12-15/raw/caac-gfxwj-20151102_8274/001.pdf"
log = base / "articles-v1-2026-12-15/原页更正.jsonl"
rows = {x["label"]: x for x in map(json.loads, log.read_text(encoding="utf8").splitlines())}
sha = hashlib.sha256(source.read_bytes()).hexdigest()
(folder / "图片").mkdir(exist_ok=True)
with pymupdf.open(source) as pdf:
    for label, box, name in [
        ("第十三条", (81, 354, 514, 415), "06-17-第十三条原页.png"),
        ("第十七条", (81, 354, 514, 415), "06-18-第十七条原页.png"),
    ]:
        entry = rows[label]
        if entry["file_sha256"] != sha:
            raise ValueError("原件已改变")
        pdf[entry["page"] - 1].get_pixmap(
            clip=box, matrix=pymupdf.Matrix(2.3, 2.3), annots=False
        ).save(folder / "图片" / name)
