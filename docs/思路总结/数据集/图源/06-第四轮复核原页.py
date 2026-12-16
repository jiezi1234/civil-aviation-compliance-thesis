"""从锁定的第三轮队列定位原文件，复现第 06 篇中第四轮的三个原页截图。"""
from pathlib import Path
from contextlib import closing
import hashlib
import sqlite3
import sys
import pymupdf

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parents[3] / 'scripts'))
from caac_review4 import queue, BASE

# 队列下标从零开始，PDF 页码从一开始，矩形坐标单位为点。
examples = (
    (167, 5, (72, 354, 532, 518), '06-14-原件条号跳跃.png'),
    (303, 31, (74, 141, 530, 349), '06-15-原件负指数.png'),
    (54, 3, (82, 117, 515, 431), '06-16-乱码条文重切.png'),
)


def render():
    rows = queue()
    folder = here.parent / '图片'
    folder.mkdir(exist_ok=True)
    with closing(sqlite3.connect((BASE/'corpus.sqlite3').as_uri()+'?mode=ro', uri=True)) as db:
        for index, page, rect, filename in examples:
            path, expected = db.execute(
                'SELECT path,file_sha256 FROM evidence WHERE unit_id=?',
                (rows[index]['单元ID'],)
            ).fetchone()
            source = BASE / path
            if hashlib.sha256(source.read_bytes()).hexdigest() != expected:
                raise ValueError(path)
            with pymupdf.open(source) as doc:
                doc[page-1].get_pixmap(clip=rect, matrix=pymupdf.Matrix(2.2, 2.2),
                                       annots=False).save(folder / filename)


if __name__ == '__main__':
    render()
