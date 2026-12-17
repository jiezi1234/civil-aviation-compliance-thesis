"""Third evaluation. Draw by source, without loading model outputs or reference labels."""
import json
import re
import sqlite3
import csv
from contextlib import closing

import caac_validation as v

p,h,pp,a=v.p,v.h,v.pp,v.a
OUT=p.DATA/"independent-v9"
PANEL=p.KG/"24-第三轮样本清单.json"
LABELS=p.KG/"24-第三轮参考预标注.json"
LOCK=p.KG/"24-第三轮评估冻结清单.json"
SEED="caac-scope-v8-file-holdout-20261217-r3"
MOD=r"(?:应当|可以|必须|不得|禁止)"
GROUPS=[
    ("例外",(1,0,1),r"除外|除非|另有规定|但[^。；]*不适用"),
    ("全部条件",(0,0,1),r"同时(?:具备|满足|符合)(?:以下|下列)条件[^：:。；]*[：:]\s*[（(]"),
    ("任选条件",(0,2,2),r"(?:下列|以下)(?:情形|行为|情况|条件)之一[^：:。；]*[：:]\s*[（(]"),
    ("连续处置",(0,3,1),r"(?:罚款|吊销|警告|责令|没收).{0,110}(?:罚款|吊销|警告|责令|没收)"),
    ("跨句承接",(0,2,2),MOD+r".+?。\s*(?:应当|可以|必须|不得|禁止|其中|其|上述|该)"),
    ("多句明示",(0,1,2),MOD+r".+?。\s*[^。；\n]{2,32}?"+MOD),
    ("分项职责",(0,1,1),MOD+r".{0,40}[：:]\s*[（(]"),
    ("普通短条",(0,2,2),MOD),
]


def select():
    with closing(sqlite3.connect(pp.DB.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows=[dict(x) for x in db.execute("select * from units order by unit_id")]
    old_panel=json.loads(v.PANEL.read_bytes())
    banned=set(old_panel["excluded_sources"]) | {s["source_id"] for s in old_panel["samples"]}
    blocked=[r for r in rows if r["source_id"] in banned]
    files={r["file_sha256"] for r in blocked}
    families={h.family(r["title"]) for r in blocked}
    old={h.article(r["body_text"]) for r in blocked}
    excluded={t for t in {r["title"] for r in rows} if any(h.similar(h.family(t),x) for x in families)}
    with (p.DATA/"quality-2026-12-15/首轮人工核对.csv").open(encoding="utf-8-sig",newline="") as f:
        audit={r["单元ID"] for r in csv.DictReader(f)}
    pool=[]
    for r in rows:
        t=r["body_text"]
        if (r["title"] in excluded or r["file_sha256"] in files or r["source_id"] in banned
                                        or r["unit_id"] in audit or h.article(t) in old or not 30<=len(t)<=205
                                        or not re.search("应当|必须|不得|可以|禁止|罚款|责令|除外|应符合|应能|应在|应由|可[\u4e00-\u9fff]",t)
                                        or re.search("废止|修订|修改为|自.*施行|�|[{}]|枪支|武器|爆炸物",t)):
                        continue
        pool.append(r)
    source={r["unit_id"]:r for r in rows}
    h.require(len(source)==18222,"Wrong corpus")
    earlier=[*old_panel["samples"],*json.loads(h.PANEL.read_bytes())["samples"]]
    h.require(all(s["source_id"] in banned for s in earlier),"Missing prior panel")
    dev=[j for j,_ in h.b.load_plan()]
    dev.extend(json.loads(line) for line in (pp.OUT/"合批对照计划.jsonl").read_text(encoding="utf8").splitlines())
    dev.extend(s["job"] for s in earlier)
    previous=sorted({h.article(t["text"]) for job in dev for t in job["targets"]+job["context_only"]})
    chosen,names,texts=[],[],[]
    ix=pp.index(rows)
    blocked_ids=sorted(banned)
    for group,counts,pattern in GROUPS:
        for section,count in zip(h.SECTIONS,counts,strict=True):
            if not count:
                continue
            available=[r for r in pool if r["section"]==section and re.search(pattern,r["body_text"],re.S)]
            for r in sorted(available,key=lambda v:h.digest(SEED+group+v["unit_id"])):
                article=h.article(r["body_text"])
                name=h.family(r["title"])
                if (r["source_id"] in banned or r["file_sha256"] in files
                        or any(h.similar(name,x) for x in names) or any(h.similar(article,x) for x in previous+texts)):
                    continue
                jobs=list(pp.plan([r],ix))
                if len(jobs)!=1 or jobs[0]["review"] or len(jobs[0]["targets"])!=1:
                    continue
                job=jobs[0]
                if any(source[t["unit_id"]]["source_id"]!=r["source_id"] or t["unit_id"] in audit
                       or h.article(t["text"]) in old for t in job["context_only"]):
                    continue
                pp.audit([r],jobs,source)
                route=a.route(job,a.candidates(job))
                if group=="普通短条" and (route!="direct" or len(r["body_text"])>100):
                    continue
                if group=="分项职责" and re.search("下列情形|下列条件|下列行为",r["body_text"]):
                    continue
                sid=f"N{len(chosen)+1:02d}"
                job["job_id"]="B"+sid
                h.require(h.digest(r["body_text"])==r["body_sha256"],"Text drift")
                keys=("source_id","section","file_sha256","url","path","page_start","page_end")
                chosen.append(dict(sample_id=sid,group=group,job=job,route=route,**{k:r[k] for k in keys}))
                names.append(name)
                texts.append(article)
                banned.add(r["source_id"])
                files.add(r["file_sha256"])
                count-=1
                if count==0:
                    break
            h.require(count==0,f"Not enough candidates for {group}/{section}: {count}")
    h.require(len(chosen)==24,"Panel size")
    return dict(samples=chosen,seed=SEED,excluded_sources=blocked_ids,eligible_units=len(pool),
                eligible_sources=len({r["source_id"] for r in pool}),excluded_audit_units=len(audit),
                groups=GROUPS,dataset="articles-v1-2026-12-15")


if __name__=="__main__":
    selected=select()
    h.save(PANEL,selected)
    print(selected["eligible_units"],selected["eligible_sources"])
    for s in selected["samples"]:
        print(s["sample_id"],s["group"],s["section"],s["job"]["targets"][0]["text"].replace("\n"," "))
