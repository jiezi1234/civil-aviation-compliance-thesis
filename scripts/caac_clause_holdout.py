"""Precommit the H comparison before source collection. Source selection and reference sealing are offline."""
import argparse
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
import re
from urllib.parse import urlparse

import caac_general_sample as prior
import caac_general_exposure as exposure
import caac_general_sources as src
import caac_general_verify as audit
import caac_clause_run as run
import caac_clause_study as study
from caac_whole_tasks import ctx, sg, ensure
from caac_whole_transfer_labels import locate

ROOT=run.ROOT
RAW=ROOT/"H原件"
SITES=ROOT/"H发布页"
CATALOG=ROOT/"H-来源登记.json"
PANEL,REF=study.paths("H")
SCREEN=study.file("H","隔离与筛查")
TOUCHED=study.file("H","已接触材料")
SPEC=study.file("H","预标注原词")
TARGET={src.BUREAU:1,src.OTHER:1}
RANGE=tuple(prior.FILTERS)
ENGINES=("tree","meaning","reading","inputs","audit","roles","resolve","links","coverage","pipeline",
         "scope","run","study","holdout")
SUPPORT=("general_verify","general_exposure","general_sample","general_sources","general_eval",
         "general_reference","whole_transfer_labels","whole_tasks","whole_run")
G_CONTACT=run.HISTORY/"09-已接触文件与上下文.json"


def sha(p):
    return sg.file_sha(p)


def freeze_record():
    run.check_origin()
    codes=[run.CODE/("caac_clause_"+n+".py") for n in ENGINES]
    codes.extend(run.CODE/("caac_"+n+".py") for n in SUPPORT)
    files=ctx.read(run.HISTORY/"01-程序与评价冻结.json")["files"].copy()
    files.update({f.relative_to(sg.ROOT).as_posix():sha(f) for f in codes})
    for f in (G_CONTACT,run.HISTORY/"02-来源登记.json",run.HISTORY/"10-归档摘要.json",
              run.raw_path("G读"),run.raw_path("G核"),run.scope_path("G"),
              study.file("G","逐片候选"),study.file("G","配对评估")):
        files[f.relative_to(sg.ROOT).as_posix()]=sha(f)
    return dict(program=files,study="H",origin=run.ORIGINAL,authority="draft_only",issued=0,
        quota=TARGET,strata=list(RANGE),seed=prior.SEED,
        population="旧库外公开民航行政文件，每个文件族一个目标条文。候选页与原件均须来自政府公开网站。",
        screen="沿用 G 的完整条号、文本长度、特征筛选、近名阈值、正文与上下文隔离及匹配顺序。"
               "先匹配来源配额，如有空位允许同一层跨来源。追加排除 G 全部候选和接触登记。"
               "逐条以另一读取方式检查页内原文。未达到满额须在预测前披露，禁止按结果换题。",
        length=[prior.MIN_LEN,prior.MAX_LEN],quota_size=sum(TARGET.values())*len(RANGE),
        grading=prior.PLAN["grading"],
        stages={"baseline":"冻结整条程序，两路原始输入，无附加投票",
                "primary":"新版第一路和结构检查","dual":"加独立阅读，不含局部",
                "final":"在双读后按已登记的范围增加一次局部复读"},
        endpoints=["action","relation","complete","strict_mode","exact_cases","negative_fp"],
        inference="先锁原文与预标注。旧版和新版用同一证据包分别发问。新版各阶段顺次增加信息，共享相同的初读。"
                  "只比较候选，禁止发布。局部复读复用第二路提供方，不能当作第三份独立证据。",
        evaluation="按动作类型加原文精确位置计分。主指标为动作精确率、召回率、F1。重抽文件族 5000 次，报告同次配对差。",
        costs=dict(total_cap=run.CAP,scale=run.SCALE,includes="G读 G核 H读 H核",on_limit="停发，保留未完成记录"))


def frozen():
    ensure(ctx.read(run.FREEZE)==freeze_record(),"Changed preregistration")


def lock():
    if not run.FREEZE.exists():
        ensure(not CATALOG.exists() and not RAW.exists() and not SITES.exists()
               and not list(ROOT.glob("H*")),"Late H freeze")
    ctx.freeze(run.FREEZE,freeze_record())
    print("program",len(ctx.read(run.FREEZE)["program"]),sha(run.FREEZE))


def official(url):
    u=urlparse(url)
    return (u.scheme in ("https","http") and (u.hostname or "").endswith(".gov.cn")
            and not u.username and not u.password)


def carrier_index():
    obj=ctx.read(CATALOG)
    ensure(obj["program"]==sha(run.FREEZE),"Catalog predates program")
    catalog=obj["items"]
    for key,p in catalog.items():
        ensure(re.fullmatch("h[a-z0-9]+",key) and p["file"] in (key+".pdf",key+".html")
               and p["channel"] in TARGET and p["listed"].strip() and p["name"].strip()
               and official(p["url"]) and official(p["page"]) and
               sha(RAW/p["file"])==p["sha"],"Invalid or changed source "+key)
        if p["channel"]==src.BUREAU:
            ensure(re.fullmatch(r"(?:db|hb|hd|xn|zn|xb|xj)\.caac\.gov\.cn",urlparse(p["page"]).hostname),
                   "Regional source missing")
        if p["url"]!=p["page"]:
            ensure(p["page_file"]==key+".html" and sha(SITES/p["page_file"])==p["page_sha"],"Invalid landing page")
    ensure({p["file"] for p in catalog.values()}=={p.name for p in RAW.iterdir() if p.is_file()},
           "Incomplete carrier inventory")
    ensure({p["page_file"]for p in catalog.values() if p["page"]!=p["url"]}==
           ({p.name for p in SITES.iterdir() if p.is_file()} if SITES.exists() else set()),"Landing page inventory")
    return catalog


@contextmanager
def source_session():
    """Use the G reader and assignment algorithm in a separate CLI process. Always restore globals."""
    saved=src.RAW,prior.TARGET
    src.RAW,prior.TARGET=RAW,TARGET
    try:
        yield
    finally:
        src.RAW,prior.TARGET=saved


def collect(catalog):
    papers,rows,state={},{},{}
    for key,p in sorted(catalog.items()):
        try:
            articles=src.extract(key,p)
        except (UnicodeError,sg.Invalid,ValueError):
            state[key]="无法取得连续条文"
            continue
        if len(articles)<3:
            state[key]="连续条号不足"
            continue
        papers[key]=p
        rows[key]=articles
        state[key]="已解析"
    return papers,rows,state


def source_text_match(p,row):
    """Locate the unbroken source with a reader independent of the article parser."""
    carrier=RAW/p["file"]
    target=row["body_text"]
    trace=row["trace"]
    if carrier.suffix==".html":
        blob=carrier.read_bytes()
        try:
            text=blob.decode("utf-8-sig")
        except UnicodeError:
            text=blob.decode("gb18030")
        parser=audit.PageText()
        parser.feed(text)
        original=src.compact("".join(parser.nodes))
        return (src.compact(p["name"]) in original and original.count(target)==1 and
                target+trace["following_label"] in original)
    import pymupdf
    with pymupdf.open(carrier) as pdf:
        start,end=trace["page_start"],trace["page_end"]
        pages=[src.compact("".join(w[4]for w in pdf[i-1].get_text("words"))) for i in range(start,end+1)]
        # Page breaks can contain running furniture. Require an exact unbroken passage for H.
        return "".join(pages).count(target)==1


def choices():
    frozen()
    catalog=carrier_index()
    previous=ctx.read(G_CONTACT)
    old=exposure.Exposure(previous)
    record,(names,files,published,corpus,known)=prior.historical()
    for p in previous["files"].values():
        names.update(p["normalized"])
        files.add(p["sha"])
        published.update(p["urls"])
    # Also exclude the previously registered pages whose original attachments were unavailable.
    for p in ctx.read(run.HISTORY/"02-来源登记.json")["items"].values():
        for field in ("name","listed"):
            if p.get(field):
                names.add(prior.family(p[field]))
        published.update(v for v in (p.get("url"),p.get("page")) if v)
    known.update(text for _,text in old.exposed)
    index=prior.CopyIndex(known)
    with source_session():
        papers,rows,state=collect(catalog)
        families=prior.clusters(papers,names,files,published,state)
        options=[]
        for k in sorted(families):
            for r in rows[k]:
                text=r["body_text"]
                if prior.qualified(text) and len(prior.article(text))>=20 and (traits:=prior.traits(text)):
                    options.append((k,r,dict.fromkeys(traits,papers[k]["channel"])))
        record.update(previous_carriers=len(previous["files"]),previous_units=len(previous["packet_units"]),
                      previous_articles=previous["parsed"],carriers=state,parsed=len(rows),
                      articles=sum(map(len,rows.values())),clusters=families,independent_clusters=len(set(families.values())),
                      eligible_cues=len(options),cues={kind:len({families[k] for k,r,g in options if kind in g})
                                                      for kind in RANGE})
        cache,reject,checked={}, {}, {}
        with src.repository(papers,rows) as db:
            while True:
                selected=prior.assignment([x for x in options if x[1]["unit_id"] not in reject],families)
                entries,packets,seen=[],{},[]
                failures=False
                for slot,k,r in selected:
                    uid=r["unit_id"]
                    if uid not in cache:
                        cache[uid]=src.packet(db,uid)
                    c=cache[uid]
                    p=papers[k]
                    terms={z:y["span"][2]for z,y in {"T":c["T"],**c["context"]}.items()}
                    norm=[prior.article(q) for q in terms.values()]
                    if uid not in checked:
                        seen_before=old.conflicts(p["sha"],{p["url"],p["page"]},{p["name"],p["listed"]},terms)
                        if seen_before:
                            checked[uid]="G 组接触记录重叠"
                        elif any(not q or q in corpus or index.overlaps(q) for q in norm):
                            checked[uid]="历史正文或上下文近似"
                        elif not source_text_match(p,r):
                            checked[uid]="原件反查未唯一吻合"
                        else:
                            checked[uid]=None
                    reason=checked[uid]
                    if reason is None and any(prior.similar(t,v)for t in norm for v in seen):
                        reason="本轮正文或上下文近似"
                    if reason:
                        reject[uid]=reason
                        failures=True
                        continue
                    sid="H%02d"%(len(entries)+1)
                    entries.append(dict(id=sid,source=k,family=families[k],file_sha=p["sha"],
                        title=p["name"],channel=p["channel"],page=p["page"],url=p["url"],stratum=slot[1],
                        cues=prior.traits(r["body_text"]),original_quota=slot[0],unit_id=uid,label=r["label"],
                        size=len(r["body_text"]),trace=r["trace"],body_sha256=r["body_sha256"],
                        context=list(c["context"])))
                    packets[sid]=c
                    seen.extend(norm)
                if not failures:
                    break
    ensure(entries and len(entries)==len({x["family"] for x in entries})==len({x["file_sha"] for x in entries}),
           "Need distinct sources")
    panel=dict(program=sha(run.FREEZE),sources=sha(CATALOG),entries=entries,families=len(entries),
               full_context_checks=True,authority="source_only")
    ensure(not old.screen(panel,packets),"G reuse")
    record.update(rejected=reject,selected={x["source"]:x["id"] for x in entries})
    touched=dict(files=catalog,clusters=families,exact_articles={sg.digest(prior.article(r["body_text"])):k
        for k in rows for r in rows[k]},units=[dict(sample=sid,slot=slot,source=u["source_id"],
        normalized=sg.digest(prior.article(u["span"][2])))for sid,c in packets.items()
        for slot,u in {"T":c["T"],**c["context"]}.items()],previous=sha(G_CONTACT),issued=0)
    return [(SCREEN,record),(PANEL,panel),(run.H_SRC,packets),(TOUCHED,touched)]


def select(save):
    if save and not PANEL.exists():
        ensure(not REF.exists() and not run.plan_path("H读").exists(),"Late source selection")
    artifacts=choices()
    a,p=(v for _,v in artifacts[:2])
    print("parsed",a["parsed"],"families",a["independent_clusters"],"cues",a["cues"])
    print("selected",p["families"],Counter(x["channel"]for x in p["entries"]),"rejected",len(a["rejected"]))
    for f,v in artifacts:
        if save:
            ctx.freeze(f,v)
        ensure(ctx.read(f)==v,"Changed independent data: "+f.name)


def labels():
    frozen()
    carrier_index()
    ensure(not run.plan_path("H读").exists() or run.H_REG.exists(),"Late prelabels")
    cases=ctx.read(run.H_SRC)
    spec=ctx.read(SPEC)
    ensure(set(cases)==set(spec) and set(cases)=={q["id"]for q in ctx.read(PANEL)["entries"]},"Missing prelabel")
    result=[]
    for sid,c in sorted(cases.items()):
        item=spec[sid]
        t=c["T"]["span"][2]
        ensure(item["note"].strip() and item["sha"]==sg.digest(t),"Prelabel source mismatch")
        events=[]
        for a in item["acts"]:
            ensure({"f","m","k"}<=set(a)<={"f","m","k",*run.reading.ROLES} and a["m"] in run.reading.MODES
                   and a["k"] in ("要求","后果"),"Invalid prelabel")
            e=dict(kind=a["k"],mode=a["m"],focus=locate(t,a["f"]))
            for k,v in run.reading.ROLES.items():
                vals=a.get(k,[])
                ensure(type(vals) is list,"Use arrays for evidence")
                e[v]=[locate(t,z) for z in vals]
                ensure(len({tuple(x) for x in e[v]})==len(e[v]),"Duplicate role")
            events.append(e)
        ensure(len({tuple(e["focus"])for e in events})==len(events),"Repeated reference position")
        result.append(dict(sample_id=sid,unit_id=c["T"]["unit_id"],body_sha256=sg.digest(t),
                           reference=events,note=item["note"]))
    ctx.freeze(REF,dict(samples=result,program=sha(run.FREEZE),human_adjudication=False,
        status="assistant_prelabel_before_inference",policy=ctx.read(run.HISTORY/"04-独立预标注.json")["policy"]))
    files={p.name:sha(p)for p in (CATALOG,SCREEN,PANEL,run.H_SRC,TOUCHED,SPEC,REF)}
    ctx.freeze(run.H_REG,dict(program=sha(run.FREEZE),files=files,actions=sum(len(r["reference"]) for r in result),
                               issued=0))
    run.validate_h()
    print("cases",len(result),"actions",ctx.read(run.H_REG)["actions"],"lock",sha(run.H_REG))


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("stage",choices=["freeze","select","seal","verify"])
    stage=ap.parse_args().stage
    if stage=="freeze":
        lock()
    elif stage=="select":
        select(True)
    elif stage=="seal":
        labels()
    else:
        select(False)
        labels()
