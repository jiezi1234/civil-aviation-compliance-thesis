"""Generate the project's standalone two-way evidence reader and the paired change registers."""
import argparse
import json
from urllib.parse import urlsplit
import caac_clause_run as run
import caac_clause_study as study
from caac_whole_tasks import sg, ctx, ensure

BASE=sg.ROOT/"docs/思路总结/知识图谱"
OUT=BASE/"附件"
READER=OUT/"45-逐片与动作双向核验.html"
TEMPLATE=BASE/"图源/45-核验页模板.html"
STAGES={"baseline":"原版","primary":"主读和结构检查","dual":"加入独立阅读","final":"再加局部复读"}
FIELDS=dict(actors="主体",recipients="相对方",materials="材料",conditions="条件",exceptions="例外",times="时限")
STATUS={"conflict":"有分歧","pending":"待核","action":"有动作","linked":"已关联","explained":"已说明"}
NODE={"article":"条","paragraph":"段","list":"清单","item":"项","clause":"分句","fragment":"片段"}


def get(tag):
    outputs=ctx.read(study.file(tag,"逐片候选"))
    report=ctx.read(study.file(tag,"配对评估"))
    p,r=study.paths(tag)
    meta={x["id"]:x for x in ctx.read(p)["entries"]}
    labels={x["sample_id"]:x for x in ctx.read(r)["samples"]}
    index=ctx.read(run.HISTORY/"02-来源登记.json" if tag=="G" else study.file("H","来源登记"))["items"]
    return outputs,report,meta,labels,index


def location(nodes,node):
    chain=[]
    while node:
        x=nodes[node]
        parent=nodes[x["parent"]]
        peers=[i for i in parent["children"] if nodes[i]["kind"]==x["kind"]]
        label={"fragment":x.get("index"),"item":x.get("number")}.get(x["kind"],peers.index(node)+1)
        chain.append(NODE[x["kind"]]+str(label))
        node=x["parent"]
    return list(reversed(chain))


def summary(e):
    return dict(h=e["focus"],k=e["kind"],m=e.get("mode","未知"),
                roles={label:e[k] for k,label in FIELDS.items() if e[k]})


def key(e):
    return e["kind"],tuple(e["focus"])


def viewer(tag,*,revised=False):
    out,report,meta,labels,index=get(tag)
    replay=ctx.read(study.file(tag,"修正回放"))
    rows={}
    for sid,d in out["results"].items():
        if revised:
            if sid not in replay["changes"]:
                continue
            d={**d,**replay["changes"][sid]}
        m=meta[sid]
        label=labels[sid]
        c=d["case"]
        cov=d["coverage"]
        filename=index[m["source"]]["file"]
        prefix="generalization-v1/候选原件" if tag=="G" else "clause-functions-v1/H原件"
        carrier=sg.ROOT/("data/caac/"+prefix)/filename
        ensure(carrier.is_file() and sg.file_sha(carrier)==m["file_sha"],"Missing offline source")
        source="../../../../data/caac/"+prefix+"/"+filename
        page=m["trace"]["page_start"]
        if page:
            source+="#page="+str(page)
        ensure(urlsplit(m["page"]).scheme in ("https","http"),"Unexpected page")
        positions={row["id"]:j for j,row in enumerate(c["cards"],1)}
        cards=[]
        for a in c["cards"]:
            cards.append(dict(**summary(a["event"]),i=a["i"],id=positions[a["id"]],
                body=a["bodies"][0],op=a["event"]["action_logic"],parent=positions.get(a["parent"]),
                operator=a["event"]["condition_logic"],origin=a["origin"],support=a["support"],
                exempt=a["exemption"],flags=a["barriers"],prior=a["proposed"],
                peers=[positions[z]for g in c["groups"] if g["id"]==a["group_id"] for z in g["members"]
                       if z!=a["id"]]))
        pieces=[]
        for x in cov["forward"]:
            record={k:x[k]for k in ("i","span","state","questions","limitations","readings")}
            record.update(path=location(d["tree"]["nodes"],x["node"]),
                          actions=[positions[z] for z in x["actions"]],linked=[positions[z]for z in x["linked"]])
            pieces.append(record)
        decisions=[]
        for a in cov["decisions"]:
            row=dict(i=a["i"],ref=a["ref"],h=a.get("focus"),disposition=a["disposition"],
                     why=a.get("reason",a.get("code")),id=positions.get(a["card"]))
            if row["disposition"]=="invalid":
                row["unanchored"]=True
            decisions.append(row)
        rows[sid]=dict(title=m["title"],label=m["label"],stratum=m["stratum"],page=m["page"],url=source,
            text=c["source"]["span"][2],note=label["note"],file_sha=m["file_sha"],issues=cov["global_issues"],
            pieces=pieces,actions=cards,decisions=decisions,empty=cov["empty"],source_page=page,
            reference=[summary(e)for e in label["reference"]],baseline=[summary(e)for e in out["baseline"][sid]],
            scores={k:(replay if revised else report)["grades"]["cases"][sid]["final"][k] for k in ("action","complete")})
        if revised:
            rows[sid]={k:rows[sid][k]for k in ("actions","pieces","decisions","empty","scores")}
            rows[sid]["edits"]=replay["changes"][sid]["revision"]["edits"]
    return rows


def write(path,text,save):
    blob=(text.rstrip()+"\n").encode("utf8")
    if save:
        path.parent.mkdir(exist_ok=True,parents=True)
        path.write_bytes(blob)
    ensure(path.read_bytes()==blob,"Different generated report: "+path.name)


def comparison(tag,save):
    out,study_data,meta,labels,index=get(tag)
    terms=study_data["grades"]
    changes=study_data["diffs"]["baseline"]["action"]
    name,scope=("45","回归") if tag=="G" else ("46","新文件首次对照")
    file=OUT/f"{name}-{scope}动作得失.md"
    rows=[f"# {name}　{scope}动作得失","",
        "同一位置按原文起止和要求或后果类别匹配。下标从 0 起，区间右端不计。点编号可查看原文、预标注说明、候选和争议。"
        "同一词语换位置或类别会同时产生漏报与多报。","",
        "| 文件与条号 | 分层 | 预标动作 | 原版命中 | 新版命中 | 多报 | 漏报 | 六类角色也完整匹配 |",
        "|---|---|---:|---:|---:|---:|---:|---:|"]
    for s,d in sorted(out["results"].items()):
        m=meta[s]
        result=terms["cases"][s]
        p=result["final"]["action"]
        rows.append(f'| [{s}　{m["title"]} {m["label"]}](./{READER.name}#{s}-1) | {m["stratum"]} | '
                 f'{len(labels[s]["reference"])} | {result["baseline"]["action"]["tp"]} | {p["tp"]} | '
                 f'{p["fp"]} | {p["fn"]} | {result["final"]["complete"]["tp"]} |')
    for code,title in (("recovered","找回旧漏报"),("lost","丢失旧命中"),("removed_fp","消除旧多报"),
                       ("new_fp","新增多报"),("remaining_fn","新版全部漏报"),("remaining_fp","新版全部多报")):
        rows.extend(["",f'## {title}（{changes["counts"][code]}）',""])
        for o in changes["items"][code]:
            s=o["sid"]
            a,b,q=o["span"]
            part=next(x["i"] for x in out["results"][s]["coverage"]["forward"] if x["span"][0]<=a<x["span"][1])
            rows.append(f'- [{s} 第 {part} 片](./{READER.name}#{s}-{part})　{o["kind"]}　{q}　`[{a}, {b})`')
        if not changes["items"][code]:
            rows.append("本组没有这一类变化。")
    rows.extend(["","## 标注依据及分歧",""])
    for sid,v in sorted(labels.items()):
        rows.append(f'- [{sid}](./{READER.name}#{sid}-1)　{v["note"]}')
    write(file,"\n".join(rows),save)


def sources(save):
    catalog=ctx.read(study.file("H","来源登记"))
    p,_=study.paths("H")
    rows=ctx.read(p)["entries"]
    folder="../../../../data/caac/clause-functions-v1/"
    content=["# 46　新文件来源与隔离清单","",
       "2026 年 12 月 21 日获取。以归档字节和条文位置为准。页面、附件或文件状态以后可能改变。"
       "所有文件仅作历史文字研究，未确认其现行效力。原件页码从 PDF 第一页起算，网页按解析后的行号定位。","",
       f"[来源登记]({folder}H-来源登记.json)　·　[筛查记录]({folder}H-隔离与筛查.json)　·　"
       f"[抽样清单]({folder}H-独立文件清单.json)　·　[接触登记]({folder}H-已接触材料.json)","",
       "| 条文 | 主分层 | 公开来源 | 本地原件 | 上下文数 |",
       "|---|---|---|---|---:|"]
    for row in rows:
        sid=row["id"]
        rec=catalog["items"][row["source"]]
        ensure(rec["sha"]==row["file_sha"],"Changed carrier")
        online=f'[{row["channel"]}]({row["page"]})'
        tr=row["trace"]
        local=folder+"H原件/"+rec["file"]
        if tr["page_start"]:
            online+=f' · [附件]({row["url"]})'
            local+="#page="+str(tr["page_start"])
            where=f'第 {tr["page_start"]} 页'
        else:
            where="网页"
        content.append(f'| [{sid}　{row["title"]} {row["label"]}](./{READER.name}#{sid}-1) | '
                       f'{row["stratum"]} | {online} | [{where}]({local}) | {len(row["context"])} |')
    content+=["","## 原件与正文校验","",
              "每一行给出原件摘要的前 16 位和目标条文摘要的前 16 位。完整 SHA-256 见抽样清单。"
              "行号为解析器的内部区间，起点为 0，右端不含。","",
              "| 样本 | 文件族 | 原件 | 条文 | 行区间 | 目标字符数 |","|---|---|---|---|---|---:|"]
    for m in rows:
        v=m["trace"]
        content.append(f'| {m["id"]} | {m["family"]} | `{m["file_sha"][:16]}` | `{m["body_sha256"][:16]}` | '
                       f'`[{v["first_line"]}, {v["end_line"]})` | {m["size"]} |')
    content+=["","## 后续隔离","",
              "下一次独立抽样合并 G、H 的来源和接触记录，包括未入选的文件、已见版本、条文和上下文。"
              "另保留两个来源登记中未能取得合格载体的标题与地址，继续隔离旧库和问答预留族。"
              "已取得的目标和候选均可用于开发回归。"]
    write(OUT/"46-新文件来源与隔离清单.md","\n".join(content),save)


PROBE={"long_focus":"长核心","recipient_tail":"相对方后的文字","shortened_focus":"缩短后剩余文字"}


def checks(save,work):
    lines=["# 47　片内追加核验清单","",
           "使用首次验证后的开发规则。点击片号查看修正回放。新增指原来既未标分歧、也未标待核的片段。"
           "圈出的文字只用于核查。表内的漏报和多报用预标注事后对照，程序生成提示时不读取预标注。",""]
    for key,name in [("G","G 组回归"),("H-replay","H 组开发回放")]:
        v=work[key]
        a=v["counts"]["additional"]
        lines+=[f'## {name}',"",f'新增 {a["pieces"]} 片，其中 {a["with_error"]} 片与动作定位或分类误差重合。'
              "多条提示可以落在同一片。表内按片段汇总，同一个核心可能同时构成漏报与多报。","",
              "| 片段 | 原片状态 | 追加提示 | 漏报 | 多报 |","|---|---|---|---|---|"]
        for q in v["detail"]:
            if not q["extra"]:
                continue
            sid,i=q["sid"],q["i"]
            probes=[d for d in v["alerts"][sid]["alerts"] if d["i"]==i]
            parts="、".join(f'{PROBE[d["code"]]}“{d["evidence"][2]}”'for d in probes)
            prefix="新增 · " if i in v["alerts"][sid]["extra_pieces"] else ""
            def render(rows):
                return "、".join(z["span"][2]for z in rows) or "—"
            lines.append(f'| [{sid} 第 {i} 片](./{READER.name}#{sid}-{i}-dev) | {prefix}{STATUS[q["state"]]} | '
                         f'{parts} | {render(q["misses"])} | {render(q["spurious"])} |')
        lines.append("")
    lines.append("未命中预标动作误差的提示也可能涉及角色、情态或分组。这里没有对这些问题作人工裁决。")
    write(OUT/"47-片内追加核验清单.md","\n".join(lines),save)


def build(save=False):
    inputs={**viewer("G"),**viewer("H")}
    work=ctx.read(run.ROOT/"结构与待核覆盖.json")["work"]
    for tag in ("G","H"):
        for sid,d in viewer(tag,revised=True).items():
            inputs[sid]["revised"]=d
        for sid,batch in work["G" if tag=="G" else "H-replay"]["alerts"].items():
            rows=inputs[sid].setdefault("revised",{})
            rows["probes"]=[dict(i=z["i"],head=z["head"],evidence=z["evidence"],label=PROBE[z["code"]],
                                 additional=not z["already_flagged"])for z in batch["alerts"]]
    payload=sg.pack(inputs).replace("<",r"\u003c").replace("&",r"\u0026").replace(">",r"\u003e")
    template=TEMPLATE.read_text("utf8")
    ensure(template.count("__PAYLOAD__")==1,"Template variable mismatch")
    write(READER,template.replace("__PAYLOAD__",payload),save)
    for tag in ("G","H"):
        comparison(tag,save)
    sources(save)
    checks(save,work)
    print("reader",len(inputs),"fragments",sum(len(v["pieces"])for v in inputs.values()),
          "cards",sum(len(v["actions"])for v in inputs.values()),"bytes",READER.stat().st_size)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write",action="store_true")
    build(ap.parse_args().write)
