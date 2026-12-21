"""Verify the G/H study archive, local links, exact reader anchors and originals. No network use."""
import argparse
from collections import Counter
import json
import re
import struct
from urllib.parse import urlsplit, unquote
from xml.etree import ElementTree

import caac_clause_reader as reader
from caac_clause_holdout import ENGINES, frozen
from caac_clause_run import ROOT, CODE, FREEZE, HISTORY
from caac_whole_tasks import sg,ctx,ensure

MANIFEST=ROOT/"归档摘要.json"
DOCS=reader.BASE
WORK=("current","regression","verify","diagnostics","review","survey","reader","figures","archive")
CHECKS=("tree","pipeline","integrity","current","review")
NUMBERS=("45","46","47")
LINK=re.compile(r"!?\[[^\]\n]*\]\(([^)\n]+)\)")
ANCHOR=re.compile(r"(G\d\d|H\d\d)-([1-9]\d*)(-dev)?(?:-a([1-9]\d*))?")


def inventory():
    py=[CODE/f"caac_clause_{n}.py" for n in (*ENGINES,*WORK)]
    tests=[CODE/f"check_caac_clause_{n}.py" for n in CHECKS]
    docs=[p for sub in ("","图源","附件","图片")for k in NUMBERS for p in (DOCS/sub).glob(k+"-*")if p.is_file()]
    data=[p for p in ROOT.rglob("*") if p.is_file() and p!=MANIFEST and
          p.suffix in {".json",".sqlite3",".pdf",".html"}]
    files=[*py,*tests,CODE/"caac_clause_render.cjs",*docs,*data]
    ensure(len(set(files))==len(files),"Repeated entry")
    for p in files:
        ensure(p.is_file() and p.resolve()==p and sg.ROOT in p.parents,"Missing or indirect path "+str(p))
        if p.suffix in {".py",".json",".md",".cjs",".svg"} or p in {reader.READER,reader.TEMPLATE}:
            b=p.read_bytes()
            ensure(not re.search(rb"sk-[\w-]{20,}",b) and b"\x00" not in b,"Bad export "+p.name)
            ensure("\ufffd" not in b.decode("utf-8"),"Broken UTF-8 "+p.name)
    return docs,dict(sorted((p.relative_to(sg.ROOT).as_posix(),sg.file_sha(p)) for p in files))


def resolve_link(base,path):
    target=(base/unquote(path)).resolve()
    ensure(target.exists() and sg.ROOT in target.parents,"Invalid local link "+path)
    return target


def validate_reader():
    text=reader.READER.read_text("utf8")
    marker='<script id="payload" type="application/json">'
    ensure(text.count(marker)==1 and "__PAYLOAD__" not in text,"Reader placeholder")
    db=json.loads(text.split(marker,1)[1].split("</script>",1)[0])
    ensure(set(db)=={tag+f"{i:02}" for tag,n in (("G",30),("H",12))for i in range(1,n+1)},"Missing case")
    for k,d in db.items():
        link=urlsplit(d["url"])
        path=resolve_link(reader.READER.parent,link.path)
        ensure(not link.scheme and sg.file_sha(path)==d["file_sha"],"Changed original "+k)
        ensure(urlsplit(d["page"]).scheme in {"http","https"},"No source page")
        if d["source_page"]:
            ensure(link.fragment==f'page={d["source_page"]}',"Wrong source page")
        for version in (d,{**d,**d["revised"]}):
            ensure("".join(q["span"][2] for q in version["pieces"])==d["text"],"Loss of text")
            for a in version["actions"]:
                q=version["pieces"][a["i"]-1]
                ensure(a["id"] in q["actions"],"Detached reader action")
                for span in (a["h"],a["body"],a["prior"]):
                    sg.span(d["text"],*span)
            for a in version.get("probes",[]):
                q=version["pieces"][a["i"]-1]
                sg.span(d["text"],*a["evidence"])
                ensure(q["span"][0]<=a["evidence"][0]<a["evidence"][1]<=q["span"][1],"Detached review")
            for a in [*version["reference"],*version["actions"],*version["baseline"]]:
                sg.span(d["text"],*a["h"])
                for values in a["roles"].values():
                    for h in values:
                        sg.span(d["text"],*h)
    return db


def anchor_ok(db,fragment):
    m=ANCHOR.fullmatch(fragment)
    ensure(m and m[1] in db,"Invalid viewer anchor "+fragment)
    d=db[m[1]]
    if m[3]:
        d={**d,**d["revised"]}
    i=int(m[2])
    ensure(i<=len(d["pieces"]),"Missing piece "+fragment)
    if m[4]:
        ensure(int(m[4]) in d["pieces"][i-1]["actions"],"Wrong action "+fragment)


def links(docs,db):
    stats=Counter()
    for k in NUMBERS:
        [article]=[p for p in docs if p.parent==DOCS and p.name.startswith(k+"-") and p.suffix==".md"]
        [svg]=[p for p in docs if p.suffix==".svg" and p.name.startswith(k+"-")]
        png=DOCS/"图片"/(svg.stem+".png")
        data=png.read_bytes()
        ensure(data[:8]==b"\x89PNG\r\n\x1a\n" and struct.unpack(">II",data[16:24])==(1725,1041),"PNG size")
        tree=ElementTree.parse(svg).getroot()
        ensure(tree.get("viewBox")=="0 0 1150 694" and tree.find("{*}title") is not None,"Figure metadata")
        body=article.read_text("utf8")
        ensure("./图片/"+png.name in body and "./图源/"+svg.name in body,"Source not linked")
        stats["figures"]+=1
    for path in sorted(p for p in docs if p.suffix==".md"):
        s=path.read_text("utf8")
        ensure(s.startswith("# ") and "{D4" not in s and s.count("```")%2==0,"Bad markdown "+path.name)
        stats["markdown"]+=1
        for href in LINK.findall(s):
            v=urlsplit(href)
            if v.scheme:
                ensure(v.scheme in ("https","http") and v.hostname and v.hostname.endswith(".gov.cn"),
                       "Unexpected external source "+v.netloc)
                stats["government_urls"]+=1
                continue
            ensure(not v.netloc and v.path.startswith("."),"Absolute markdown link")
            p=resolve_link(path.parent,v.path)
            stats["local"]+=1
            if v.fragment:
                if p==reader.READER:
                    anchor_ok(db,v.fragment)
                    stats["anchors"]+=1
                else:
                    ensure(p.suffix==".pdf" and re.fullmatch(r"page=[1-9]\d*",v.fragment),"Unknown fragment")
    return dict(stats)


def review(save=False):
    frozen()
    prior=ctx.read(HISTORY/"10-归档摘要.json")
    for name,digest in prior.items():
        ensure(sg.file_sha(sg.ROOT/name)==digest,"Prior archive changed "+name)
    docs,files=inventory()
    db=validate_reader()
    stats=links(docs,db)
    summary=dict(description="G 回归、H 首次对照与后续开发回放。候选不可直接入图。",
                 issued=0,first_lock=sg.file_sha(FREEZE),previous_files=len(prior),
                 originals=len(db),links=stats,files=files)
    if save:
        ctx.freeze(MANIFEST,summary)
    ensure(sg.pack(ctx.read(MANIFEST))==sg.pack(summary),"Archive mismatch")
    print("verified",len(files),"files,",len(db),"originals,",stats,"issued",0)
    print(sg.file_sha(MANIFEST),MANIFEST.name)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seal",action="store_true",help="Write the initial file list, never replace it")
    review(parser.parse_args().seal)
