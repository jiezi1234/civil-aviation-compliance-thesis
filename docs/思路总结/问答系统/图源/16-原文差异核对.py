"""Render all noncontinuous PDF positions. Use the original PDF glyphs, not OCR."""
from difflib import SequenceMatcher
from pathlib import Path
import argparse
import math
import subprocess
import sys
from tempfile import TemporaryDirectory

import pymupdf as pdf

BASE=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(BASE/"scripts"))
from qa_eval.condition_audit import ROOT
from qa_eval.originals import original, read_rows
from qa_eval.protocol import load, norm


def positions(raw):
    chars=[]
    for page in raw:
        for block in page.get_text("rawdict")["blocks"]:
            for line in block.get("lines",[]):
                for span in line["spans"]:
                    for char in span["chars"]:
                        for symbol in norm(char["c"]):
                            chars.append((symbol,page.number,pdf.Rect(char["bbox"])))
    return chars


def snippets(rows,documents):
    entries=[]
    for idx,(uid,row) in enumerate(sorted(rows.items()),1):
        doc=pdf.open(original(row))
        documents.append(doc)
        pages=list(doc.pages(row["page_start"]-1,row["page_end"]))
        chars=positions(pages)
        text="".join(c[0] for c in chars)
        assert text==norm("".join(page.get_text() for page in pages))
        body=norm(row["body_text"])
        seq=SequenceMatcher(None,body,text,autojunk=False)
        for op,i,j,k,l in seq.get_opcodes():
            if op=="equal" or (i==j and i in (0,len(body))):
                continue
            a,b=body[i:j],text[k:l]
            assert (a,b)==(",","9") or not a
            # A page break may span a footer and a header from two different pages.
            for n in sorted({x[1] for x in chars[k:l]}):
                rect=pdf.Rect()
                for _,p,box in chars[k:l]:
                    if n==p:
                        rect.include_rect(box)
                entries.append((idx,doc,n,rect,op=="replace",i))
    return entries


def render(items,dest):
    cols=4
    width,height=155,40
    sheet=pdf.open()
    page=sheet.new_page(width=width*cols,height=height*math.ceil(len(items)/cols))
    for j,(idx,doc,p,box,punct,offset) in enumerate(items):
        x,y=width*(j%cols),height*(j//cols)
        mid=(box.x0+box.x1)/2
        mid_y=(box.y0+box.y1)/2
        w=max(111,box.width+12)
        clip=pdf.Rect(mid-w/2,mid_y-11,mid+w/2,mid_y+11)&doc[p].rect
        page.draw_rect(pdf.Rect(x+1,y+1,x+width-1,y+height-1),color=(.75,.81,.84),width=.4)
        page.insert_text((x+5,y+10),f"{idx:02}   p.{p+1}   +{offset}",fontname="cour",fontsize=8,color=(.15,.32,.4))
        target=pdf.Rect(x+4,y+12,x+width-4,y+height-4)
        page.show_pdf_page(target,doc,p,clip=clip)
        if punct:
            page.draw_line((x+width/2,y+34),(x+width/2,y+38),color=(.75,.18,.05),width=1)
    tmp=BASE/"tmp/pdfs"
    tmp.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=tmp) as folder:
        path=Path(folder)/"positions.pdf"
        sheet.save(path,garbage=3,deflate=True)
        subprocess.run(["pdftoppm","-r","160","-singlefile","-png",str(path),str(dest.with_suffix(""))],check=True)
    print(len(items),dest.name)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,default=ROOT)
    args=parser.parse_args()
    audit=load(args.source/"originals.json")
    rows=read_rows({u for u,a in audit.items() if a["body_match"]!="normalized"})
    docs=[]
    try:
        render(snippets(rows,docs),Path(__file__).resolve().parents[1]/"图片/16-03-原文差异核对.png")
    finally:
        for doc in docs:
            doc.close()


if __name__=="__main__":
    main()
