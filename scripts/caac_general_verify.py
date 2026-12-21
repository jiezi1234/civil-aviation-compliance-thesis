"""Offline, independent recount and replay of G. No credentials, network calls or database writes."""
from collections import Counter
from contextlib import ExitStack
from html.parser import HTMLParser
from hashlib import sha256
from pathlib import Path
import re
import socket
import struct
from unittest.mock import patch
from urllib.parse import unquote
from xml.etree import ElementTree
from zipfile import ZipFile

import caac_general_compare as compare
import caac_general_diagnose as diag
import caac_general_eval as ge
import caac_general_exposure as exposure
import caac_general_lock as lock
import caac_general_reader as reader
import caac_general_robust as robust
import caac_general_run as drive
import caac_general_sample as sample
import caac_general_score as score
import caac_general_stress as stress
import caac_whole_archive as old
from caac_general_lock import ctx, sg, ROOT, CODE, ensure
from caac_general_sources import RAW, compact, STUDY

PINS={
    drive.DRIVER:"83f90a2711bbf052ff9e3a8365ba8484ca5cc3b94836507feb8a65fcd085476a",
    drive.LEDGER:"790cdc2148430ff1d3db35d26b583bb85b8ae89701d3593f10b7e42df82b6e8b",
    score.pred.PREDICTED:"6873c73944c2c879211ece949b2080f86fdc39a6e64dd61b1433d71b8a3fe315",
    score.REPORT:"528f59d4dd2cf03893db7a4f5c3a4473137bdc3a3d312a8b44f6053f8ae91c35",
    diag.REPORT:"d77f5fe4ed4d6bb473342c07f66a600c6be472451975e4df4ac9829012665136",
    compare.REPORT:"70eb21ede48380c981ff7158499a8daf13ad0b68e63532b7d7f1513447953294",
    stress.REPORT:"79c75c2ad607e7f48e3ad1394603a91e068767bfc994b0e1ba0c75b615e30531",
    robust.REPORT:"ab440bb3ff51748ef7544b0cdc0d1a8faae6eae96fbd40ef452d89bde35513fb",
}
DIGESTS=ROOT/"10-归档摘要.json"
DOC=ctx.DOC.parent


def block(*args,**kwargs):
    raise sg.Invalid("Offline audit forbids network and live work")


def bag(rows,field):
    """Derive a separate global count with explicit sample IDs. No scorer or matching helpers."""
    c=Counter()
    for sid,events in rows.items():
        for e in events:
            h=(sid,e["kind"],tuple(e["focus"]))
            args=tuple(sorted((r,tuple(span)) for r in ("conditions","actors","materials","recipients","times","exceptions")
                              for span in e[r]))
            if field=="action":
                c[h]+=1
            elif field=="complete":
                c[(h,args)]+=1
            elif field=="strict_mode":
                c[(h,args,e["mode"])]+=1
            else:
                c.update((h,r,t) for r,t in args if field in ("relation",r))
    return c


def recount(labels,outputs,grades):
    for name,rows in outputs.items():
        ensure(set(rows)==set(labels),"Missing set member")
        for field in ("action","relation","complete","strict_mode",*ge.ROLES):
            a,b=bag(labels,field),bag(rows,field)
            hits=sum(min(v,b[k]) for k,v in a.items())
            n,m=sum(a.values()),sum(b.values())
            actual=grades["diagnostics"][name][field] if field=="strict_mode" else grades["totals"][name][field]
            result=dict(tp=hits,fn=n-hits,fp=m-hits,precision=round(hits/m,6) if m else None,
                        recall=round(hits/n,6) if n else None,f1=round(2*hits/(n+m),6) if n+m else None)
            ensure(actual==result, "Independent score mismatch: "+name+" "+field)


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.nodes=[]

    def handle_data(self, data):
        self.nodes.append(data)


def source_match(items):
    """Recheck every complete passage without using the article splitter."""
    import pymupdf
    counts=Counter()
    for sid,x in items.items():
        meta=x["meta"]
        target=x["source"]
        trace=meta["trace"]
        path=RAW / x["carrier"]
        ensure(sg.file_sha(path)==meta["file_sha"] and sg.digest(target)==meta["body_sha256"],"Unbound source")
        if path.suffix==".html":
            data=path.read_bytes()
            try:
                page=data.decode("utf-8-sig")
            except UnicodeDecodeError:
                page=data.decode("gb18030")
            parser=PageText()
            parser.feed(page)
            text=compact("".join(parser.nodes))
            ensure(text.count(target)==1 and target+trace["following_label"] in text and meta["title"] in text,
                   "Non-unique HTML evidence "+sid)
            counts["html"]+=1
        else:
            start,end=trace["page_start"],trace["page_end"]
            with pymupdf.open(path) as pdf:
                pages=[compact("".join(part[4] for part in pdf[p-1].get_text("words"))) for p in range(start,end+1)]
                if len(pages)==1:
                    ensure(target in pages[0],"PDF clause text missing "+sid)
                else:
                    ensure(len(pages)==2,"Unexpected page interval")
                    # Require matching prefix and suffix on the exact pages. Exclude only printed page numbers.
                    a,b=pages
                    ensure(any(target[:i] in a and target[i:] in b and
                               re.fullmatch(r"[-—－–─\d]*",a.split(target[:i],1)[1]) and
                               re.fullmatch(r"[-—－–─\d]*",b.split(target[i:],1)[0])
                               for i in range(1,len(target))), "Broken page join "+sid)
            counts["pdf"]+=1
            counts["pdf_pages"]+=len(pages)
    return dict(counts)


def file_inventory():
    files=[p for p in ROOT.rglob("*") if p.is_file() and p!=DIGESTS and not p.name.endswith(".lock")]
    files.extend(p for p in CODE.glob("*caac_general*") if p.is_file())
    files.extend(p for p in DOC.rglob("*") if p.is_file() and p.name.startswith(("41-","42-","43-")))
    out={}
    for p in sorted(files,key=lambda x:x.as_posix()):
        ensure(not p.is_symlink() and sg.ROOT in p.resolve().parents,"Unsafe archive input")
        ensure(not p.name.endswith(("-wal","-shm","-journal",".env")),"Transient or sensitive archive member")
        if p.suffix.lower() not in {".pdf",".png"}:
            ensure(not re.search(rb"sk-[a-zA-Z0-9_-]{20,}",p.read_bytes()), "Potential credential in "+p.name)
        out[p.relative_to(sg.ROOT).as_posix()]=sg.file_sha(p)
    return out


def check_docs(items):
    ensure(reader.render(items)==reader.HTML.read_bytes() and reader.table(items)==reader.TABLE.read_bytes()
           and ctx.read(reader.SUMMARY)==reader.concise(), "Reader or table differs")
    links=0
    pages=[p for p in DOC.rglob("*.md") if p.name.startswith(("41-","42-","43-"))]
    ensure(len([p for p in pages if p.parent==DOC])==3,"Missing write-up")
    for f in pages:
        for ref in re.findall(r"\]\(([^)\n]+)\)",f.read_text(encoding="utf-8")):
            if ref.startswith(("https://","http://")):
                continue
            path,_,anchor=ref.partition("#")
            target=(f.parent/unquote(path)).resolve()
            ensure(target.exists() and sg.ROOT in target.parents, f"Broken link {f.name} {ref}")
            if target==reader.HTML and anchor:
                hit=re.fullmatch(r"(G\d{2})(?:-(\d+))?",anchor)
                ensure(hit and hit[1] in items,"Unknown sample deep link")
                x=items[hit[1]]
                ensure(1<=int(hit[2] or 1)<=len(x["details"])+len(x["extras"]),"Unknown event deep link")
            links+=1
    for n in (41,42,43):
        f,=list((DOC/"图源").glob(f"{n}-01-*.svg"))
        img=DOC/"图片"/(f.stem+".png")
        ensure(ElementTree.parse(f).getroot().attrib["viewBox"]=="0 0 1150 694","Unexpected SVG dimensions")
        ensure(struct.unpack(">II",img.read_bytes()[16:24])==(1725,1041),"Unexpected PNG dimensions")
    return links


def sealed():
    for f,digest in PINS.items():
        ensure(sg.file_sha(f)==digest,"Changed evidence "+f.name)
    reg=lock.validate(STUDY)
    with ZipFile(lock.ARCHIVE) as z:
        ensure(sorted(z.namelist())==sorted(reg["files"]), "Unbound source archive")
        for name,h in reg["files"].items():
            ensure(sha256(z.read(name)).hexdigest()==h,"Backup drift "+name)


def verify(with_docs=True):
    with ExitStack() as stack:
        for obj,fn in ((socket.socket,"connect"),(socket.socket,"connect_ex"),(socket,"create_connection"),
                       (socket,"getaddrinfo"),(drive.engine,"live"),(drive.engine,"credentials")):
            stack.enter_context(patch.object(obj,fn,block))
        sealed()
        audit,panel,cases=sample.prepare()
        report,fees=score.evaluate()
        ensure(ctx.read(score.REPORT)==report and ctx.read(score.COST)==fees,"Recomputed result changed")
        prediction=ctx.read(score.pred.PREDICTED)
        candidates=sum(old.verify_case(s,c,cases[s]) for s,c in prediction["cases"].items())
        refs={r["sample_id"]:r["reference"] for r in score.reference.build()["samples"]}
        recount(refs,score.events(prediction),report["grades"])
        ensure(diag.generate()==ctx.read(diag.REPORT),"Attribution drift")
        ensure(compare.generate()==ctx.read(compare.REPORT),"Historical replay drift")
        ensure(stress.generate()==ctx.read(stress.REPORT),"Sensitivity drift")
        ensure(robust.generate()==ctx.read(robust.REPORT),"File influence or group scores changed")
        reuse=exposure.verify()
        items=reader.dataset()
        sources=source_match(items)
        links=check_docs(items) if with_docs else None
        if DIGESTS.exists() and with_docs:
            ensure(file_inventory()==ctx.read(DIGESTS),"Archive inventory changed")
        return dict(samples=report["cases"],families=panel["families"],sources=sources,
                    qa_reserved=audit["qa_families"],reference_actions=report["references"],
                    reference_relations=report["roles"],candidates=candidates,paired=report["reviewer"]["paired"],
                    prior_calls=fees["calls"],held=fees["held"],issued=report["issued"],local_links=links,
                    live_calls=0,reuse=reuse)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seal",action="store_true",help="Freeze a completed archive or check the old receipt")
    flags=parser.parse_args()
    status=verify()
    if flags.seal:
        ctx.freeze(DIGESTS,file_inventory())
    ensure(DIGESTS.is_file(),"Run --seal once at the end of a complete offline check")
    print(status)
    print("files",len(ctx.read(DIGESTS)),"sha",sg.file_sha(DIGESTS))
