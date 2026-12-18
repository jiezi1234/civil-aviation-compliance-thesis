"""Read-only, offline check of new evidence, reports, graph receipt, reader, notes and drawings."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import unquote
import hashlib
import json
import re
import struct
import xml.etree.ElementTree as ET

import caac_foundation_figures as foundation
import caac_whole_archive as archive
import caac_whole_diagnostics as diagnostic
import caac_whole_figures as figures
import caac_whole_graph as graph
import caac_whole_reader as reader
import caac_whole_reread as reread
import caac_whole_references as references
from caac_whole_archive import sg, ctx, ensure, ROOT

DOC=ctx.DOC.parent
NUM=("38-","39-","40-")
PAGE_SHA={
    4:"59d1b5bc129e176180da0ad4914de29e35e7c81569a2deb5050d6727ff117542",
    5:"c71f0cfcb4cb1cc395b0cfe9b936900569e231aa2d9bee2601de3d464d909185",
    6:"b396a9e94f6345ef95c25d48dd52236259568d70a09f668b326a466bdc2b465d",
    88:"f6eea0bba85a9834b8fc9d2d4388be591eb1f6fba372f84175d4abe6ec6d5610",
    89:"e25842f4e61767355ab2ed0be566a59b9c0aede68801246b2b9a88cb10a42e28",
}
PNG=b"\x89PNG\r\n\x1a\n"
SENSITIVE=re.compile(rb"sk-[a-zA-Z0-9_]{18,}|Authorization.{1,5}Bearer\s+[a-zA-Z0-9_]{22,}",re.I)
REPORT_SHA="b0140658ebc184552ebf710bda1e3b2f1dbbe215eb7a2ce152cd24089bcf1e9b"
PROOF_SHA="cb6549ad64e5ecf9510e681f78b5441767e20220d51a54f56889c2ea756821da"


def paths():
    files=([p for p in (sg.ROOT/"scripts").glob("*caac_whole*") if p.is_file()]+
           [p for p in ROOT.iterdir() if p.is_file() and not p.name.endswith(".lock")]+
           [p for p in DOC.rglob("*") if p.is_file() and p.name.startswith(NUM)])
    return sorted(files,key=lambda x:x.as_posix())


def links(path,text,valid):
    ensure(text.count(chr(96)*3)%2==0 and text.count("~~~")%2==0,"Open code fence")
    n=hits=0
    for a in re.findall(r"\]\(([^)]+)\)",text):
        if a.startswith("https://"):
            continue
        filename,_,fragment=unquote(a).partition("#")
        u=(path.parent/filename).resolve()
        ensure(sg.ROOT in u.parents and u.is_file(),"Broken path in "+path.name+" → "+a)
        n+=1
        if fragment:
            ensure(u==reader.HTML.resolve() and fragment in valid,"Unknown evidence position: "+a)
            hits+=1
    return n,hits


def images(files):
    with TemporaryDirectory() as p:
        with patch.object(foundation,"BASE",Path(p)),patch.object(figures,"BASE",Path(p)):
            figures.generate()
        sources={a.name:a.read_bytes() for a in Path(p).glob("*.svg")}
    check={f.name:f.read_bytes() for f in files if f.suffix==".svg"}
    ensure(len(sources)==3 and sources==check,"Stale editable diagram")
    for file in (x for x in files if x.suffix==".svg"):
        root=ET.fromstring(check[file.name])
        ensure(root.attrib["viewBox"]=="0 0 1150 694","Unexpected vector bounds")
        raster=DOC/"图片"/(file.stem+".png")
        content=raster.read_bytes()
        ensure(content.startswith(PNG) and struct.unpack(">II",content[16:24])==(1725,1041),
               "Unexpected raster size")
    for page,digest in PAGE_SHA.items():
        p=DOC/"图片"/f"38-02-引条原页-{page:03}.png"
        ensure(sg.file_sha(p)==digest,"Reference page changed")
    ensure(len([p for p in files if p.suffix==".png"])==len(sources)+len(PAGE_SHA),"Wrong number of images")


def presentation():
    data=reader.build()
    ensure(reader.render(data).encode()==reader.HTML.read_bytes(),"Obsolete offline reader")
    ensure(reader.index(data).encode()==reader.INDEX.read_bytes(),"Obsolete clause index")
    valid={s+"-"+str(x["event"]["focus"][0]) for s,c in data["cases"].items() for x in c["items"]}
    ensure(len(valid)==151,"Reader candidates changed")
    valid.update(data["cases"])
    files=paths()
    images(files)
    notes=[p for p in files if p.parent==DOC]
    ensure(len(notes)==3 and tuple(p.name[:3] for p in notes)==NUM,"Missing notes")
    n=anchors=0
    entries={}
    types=Counter()
    for p in files:
        ensure(p.resolve()==p and sg.ROOT in p.parents,"File outside the project")
        b=p.read_bytes()
        ensure(not SENSITIVE.search(b),"Potential embedded credential: "+p.name)
        types[p.suffix]+=1
        if p.suffix==".py":
            compile(b.decode("utf8"),str(p),"exec")
        if p.suffix==".json":
            json.loads(b)
        if p.suffix==".md":
            a,h=links(p,b.decode("utf8"),valid)
            n+=a
            anchors+=h
        entries[p.relative_to(sg.ROOT).as_posix()]=hashlib.sha256(b).hexdigest()
    return dict(files=len(entries),types=dict(types),links=n,anchors=anchors,
                digest=hashlib.sha256(json.dumps(entries,sort_keys=True).encode()).hexdigest())


def evidence():
    ensure(sg.file_sha(archive.REPORT)==REPORT_SHA and sg.file_sha(graph.PROOF)==PROOF_SHA,
           "Sealed report or rollback receipt changed")
    replay,meta=archive.rebuild()
    ensure(replay==graph.load() and meta==ctx.read(archive.REPORT),"Different archive")
    ensure(meta["cost"]==ctx.read(archive.cost.REPORT),"Different usage report")
    ensure(diagnostic.build()==ctx.read(diagnostic.OUT),"Different explanation")
    ensure(reread.build()==ctx.read(reread.REPORT),"Different strict blind alignment")
    refs=references.build()
    ensure(refs==ctx.read(references.REPORT) and references.INDEX.read_bytes()==references.markdown(refs).encode(),
           "Stale reference evidence")
    g=graph.export(replay)
    ensure(g==ctx.read(graph.GRAPH),"Changed graph")
    summary=graph.summary(g)
    ensure(ctx.read(graph.PROOF)==dict(summary,rollback=True,remaining=0),"Unverified graph receipt")
    return dict(clauses=len(replay["cases"]),candidates=meta["all"]["candidates"],
                citation_scope=refs["counts"],
                issued=meta["publication"]["issued"],nodes=summary["nodes"],edges=summary["edges"],
                walks=summary["paths"],historical_calls=meta["cost"]["calls"],live_calls=0)


def main():
    with patch("socket.socket.connect",side_effect=AssertionError("Offline verification only")):
        print(sg.pack(dict(evidence=evidence(),presentation=presentation())))


if __name__=="__main__":
    main()
