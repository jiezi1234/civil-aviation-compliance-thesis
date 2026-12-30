"""从 PDF 原件逐行截取差异处，防止页眉与页脚被并为一个跨页矩形。"""

import argparse
from difflib import SequenceMatcher
from pathlib import Path
import runpy

HERE = Path(__file__).resolve()
HOME = HERE.parents[1]
BASE = runpy.run_path(str(HERE.with_name("16-原文差异核对.py")))
pdf, norm = BASE["pdf"], BASE["norm"]


def glyphs(rows, docs):
    items = []
    for i, (uid, row) in enumerate(sorted(rows.items()), 1):
        doc = pdf.open(BASE["original"](row))
        docs.append(doc)
        pages = list(doc.pages(row["page_start"]-1, row["page_end"]))
        chars=BASE["positions"](pages)
        text="".join(c[0] for c in chars)
        assert text==norm("".join(page.get_text() for page in pages)),uid
        body=norm(row["body_text"])
        for op,a,b,c,d in SequenceMatcher(None,body,text,autojunk=False).get_opcodes():
            if op=="equal" or (a==b and a in (0,len(body))):
                continue
            assert c<d, (uid,a,b)
            # Keep each header, footer or mapped punctuation near its own baseline.
            strips=[]
            for _,page,rect in chars[c:d]:
                if not strips or page!=strips[-1][0] or abs(strips[-1][1].y0-rect.y0)>4:
                    strips.append((page, pdf.Rect(rect)))
                else:
                    strips[-1][1].include_rect(rect)
            for page,box in strips:
                items.append((i,doc,page,box,op=="replace",a))
    return items


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--pages",type=Path,default=HOME/"附件/19-无定位与多轮综合评估/originals.json")
    ap.add_argument("--output",type=Path,default=HOME/"图片/19-03-原件差异核对.png")
    args=ap.parse_args()
    pages=BASE["load"](args.pages)
    selected={u for u,p in pages.items() if p["body_match"]!="normalized"}
    docs=[]
    try:
        raw=BASE["read_rows"](selected)
        BASE["render"](glyphs(raw,docs),args.output)
    finally:
        for doc in docs:
            doc.close()


if __name__=="__main__":
    main()
