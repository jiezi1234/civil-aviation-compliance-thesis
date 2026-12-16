"""Render two original-page examples, preserving the source pixels."""
from pathlib import Path
import sqlite3
import hashlib
import pymupdf

here = Path(__file__).resolve().parent
root = here.parents[3] / 'data/caac/2026-12-15'
examples = [
    ('caac-gfxwj-20220704_213952:F001:7f93f3372602:U00055',
     18, (75, 153, 524, 237), '06-09-提取为９的逗号.png'),
    ('caac-gfxwj-20200827_204260:F001:942129250a6b:U00034',
     13, (97, 209, 525, 245), '06-10-分值中的数字９.png'),
]
with sqlite3.connect((root/'corpus.sqlite3').as_uri()+'?mode=ro', uri=True) as db:
    for uid, pg, box, name in examples:
        path, sha = db.execute('SELECT path,file_sha256 FROM evidence WHERE unit_id=?',(uid,)).fetchone()
        assert hashlib.sha256((root/path).read_bytes()).hexdigest()==sha
        with pymupdf.open(root/path) as doc:
            doc[pg-1].get_pixmap(clip=box, matrix=pymupdf.Matrix(2.5,2.5)).save(here.parent/'图片'/name)
