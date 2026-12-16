"""Re-render the three evidence clips from their original pages."""
import hashlib
import sqlite3
from pathlib import Path

import pymupdf

here = Path(__file__).resolve().parent
base = here.parents[3]/'data/caac/2026-12-15'
examples = [
    ('8524446b6601',4,(69,507,523,672),'06-11-原页秒和百分号.png'),
    ('5ce5140fa23a',36,(69,330,525,393),'06-12-条号中的圆圈零.png'),
    ('de4d763e053c',12,(74,81,530,167),'06-13-附件中的金额文字.png')
]
with sqlite3.connect((base/'corpus.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
    for suffix,page,rect,file in examples:
        [(path,sha)] = db.execute('SELECT DISTINCT path,file_sha256 FROM evidence WHERE doc_version_id LIKE ?',('%:'+suffix,)).fetchall()
        assert hashlib.sha256((base/path).read_bytes()).hexdigest()==sha
        with pymupdf.open(base/path) as pdf:
            pdf[page-1].get_pixmap(matrix=pymupdf.Matrix(2.3,2.3),clip=rect).save(here.parent/'图片'/file)
