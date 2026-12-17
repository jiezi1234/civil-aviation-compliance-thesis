"""Fourth independent file panel. Sampling never reads a model prediction or reference."""
import csv
import json
import re
import sqlite3
from contextlib import closing
import caac_third_panel as third

v,p,h,pp,a=third.v,third.p,third.h,third.pp,third.a
OUT=p.DATA/"independent-v13"
PANEL=p.KG/"28-第四轮样本清单.json"
LABELS=p.KG/"28-第四轮参考预标注.json"
LOCK=p.KG/"28-第四轮评估冻结清单.json"
SEED="caac-subjects-v12-holdout-20261217-r4"
MOD=r"(?:应当|可以|必须|不得|禁止|无需|应由)"
OFFICE=r"(?:部门|企业|机构|单位|管理局|委员会|承运人|申请人|公司|管理人|人员|机关|经营人|机场|航空局|局方|托运人|运营人)"


def population():
    with closing(sqlite3.connect(pp.DB.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows=[dict(r) for r in db.execute("SELECT * FROM units ORDER BY unit_id")]
    h.require(len(rows)==18222,"Wrong corpus")
    panels=[json.loads(f.read_bytes()) for f in (h.PANEL,v.PANEL,third.PANEL)]
    earlier=[s for panel in panels for s in panel["samples"]]
    dev=[job for job,_ in h.b.load_plan()]
    dev.extend(json.loads(line) for line in (pp.OUT/"合批对照计划.jsonl").read_text(encoding="utf8").splitlines())
    dev.extend(s["job"] for s in earlier)
    source={r["unit_id"]:r for r in rows}
    used=[t for job in dev for t in job["targets"]+job["context_only"]]
    banned=set(panels[-1]["excluded_sources"])|{s["source_id"] for s in earlier}
    banned.update(source[t["unit_id"]]["source_id"] for t in used)
    blocked=[r for r in rows if r["source_id"] in banned]
    files={r["file_sha256"] for r in blocked}
    families={h.family(r["title"]) for r in blocked}
    old={h.article(r["body_text"]) for r in blocked}
    excluded={t for t in {r["title"] for r in rows} if any(h.similar(h.family(t),x) for x in families)}
    previous=sorted({h.article(t["text"]) for t in used})
    with (p.DATA/"quality-2026-12-15/首轮人工核对.csv").open(encoding="utf-8-sig",newline="") as f:
        audit={r["单元ID"] for r in csv.DictReader(f)}
    pool=[]
    for r in rows:
        text=r["body_text"]
        if (r["title"] in excluded or r["file_sha256"] in files or r["source_id"] in banned
                or r["unit_id"] in audit or h.article(text) in old or not 30<=len(text)<=205
                or not re.search("应当|必须|不得|可以|禁止|罚款|责令|除外|应符合|应能|应在|应由|可[\u4e00-\u9fff]",text)
                or re.search("废止|修订|修改为|自.*施行|�|[{}]|枪支|武器|爆炸物",text)):
            continue
        pool.append(r)
    return rows,pool,banned,files,source,previous,old,audit


CUES={
    "跨句省略":MOD+r"[^。]*。\s*(?:还|并|同时|每年|每月)?"+MOD,
    "前文回指":MOD+r"[^。]*。\s*(?:上述|前述|该|其|此|这些)[^。；]{1,28}"+MOD,
    "主体切换":OFFICE+MOD+r"[^。]{2,}。\s*[^。；]{0,28}"+OFFICE+MOD,
    "处罚分支":r"(?:罚款|吊销|警告|责令|没收|处以)[^。]*[；;][^。]{1,68}(?:罚款|吊销|警告|责令|没收|暂扣|处以)",
    "共同例外":r"除外|除非|另有规定|但[^。；]*不适用",
    "全部条件":r"同时(?:具备|满足|符合)(?:以下|下列)条件[^：:。；]*[：:]\s*[（(]",
    "任选条件":r"(?:下列|以下)(?:情形|行为|情况|条件)之一[^：:。；]*[：:]\s*[（(]",
    "分项职责":MOD+r".{0,40}[：:]\s*[（(]",
    "材料并列":r"(?:提交|提供|报送|出具|保存|携带).{0,70}(?:书|报告|证|表|材料|单|记录|资料|证明|清单)(?:、|和|及|以及|或者).{0,36}(?:书|报告|证|表|材料|单|记录|资料|证明|清单)",
    "履行时间":r"(?:自|从)[^。]{2,40}(?:起|之日)[^。]{0,25}(?:内|前|后)|(?:每年|每月|每季度|至少每|个工作日内|小时内)",
    "普通短条":MOD,
}

GROUPS=[
    ("跨句省略",(1,1)),("前文回指",(1,1)),("主体切换",(1,2)),("处罚分支",(3,0)),
    ("共同例外",(1,1)),("任选条件",(1,1)),("分项职责",(1,1)),
    ("材料并列",(1,2)),("履行时间",(1,2)),("普通短条",(1,1)),
]


def select():
    rows,pool,banned,files,source,previous,old,audit=population()
    selected,names,texts=[],[],[]
    ix=pp.index(rows)
    excluded=sorted(banned)
    for group,counts in GROUPS:
        for section,n in zip(("MHGZ","GFXWJ"),counts,strict=True):
            if not n:
                continue
            matched=[r for r in pool if r["section"]==section and re.search(CUES[group],r["body_text"],re.S)]
            for r in sorted(matched,key=lambda r:h.digest(SEED+group+r["unit_id"])):
                name=h.family(r["title"])
                if (r["source_id"] in banned or r["file_sha256"] in files or any(h.similar(name,x) for x in names)):
                    continue
                if group=="分项职责" and re.search("下列情形|下列条件|下列行为",r["body_text"]):
                    continue
                jobs=list(pp.plan([r],ix))
                if len(jobs)!=1 or jobs[0]["review"] or len(jobs[0]["targets"])!=1:
                    continue
                job=jobs[0]
                if any(source[t["unit_id"]]["source_id"]!=r["source_id"] or t["unit_id"] in audit
                       or h.article(t["text"]) in old for t in job["context_only"]):
                    continue
                fragments=[h.article(t["text"]) for t in job["targets"]+job["context_only"]]
                if any(h.similar(val,x) for val in fragments for x in previous+texts):
                    continue
                pp.audit([r],jobs,source)
                route=a.route(job,a.candidates(job))
                if group=="普通短条" and (route!="direct" or len(r["body_text"])>100):
                    continue
                sid=f"Q{len(selected)+1:02d}"
                job["job_id"]="B"+sid
                h.require(h.digest(r["body_text"])==r["body_sha256"] and
                          job["targets"][0]["text"]==r["body_text"],"Target drift")
                keys=("source_id","section","file_sha256","url","path","page_start","page_end")
                selected.append(dict(sample_id=sid,group=group,job=job,route=route,**{k:r[k] for k in keys}))
                names.append(name)
                texts.extend(fragments)
                banned.add(r["source_id"])
                files.add(r["file_sha256"])
                n-=1
                if not n:
                    break
            h.require(n==0,f"Too few eligible sources for {group}/{section}: {n}")
    h.require(len(selected)==24,"Wrong panel size")
    return dict(samples=selected,seed=SEED,excluded_sources=excluded,eligible_units=len(pool),
                eligible_sources=len({r["source_id"] for r in pool}),excluded_audit_units=len(audit),
                groups=GROUPS,dataset="articles-v1-2026-12-15",
                all_condition_matches=sum(bool(re.search(CUES["全部条件"],r["body_text"])) for r in pool))


if __name__=="__main__":
    chosen=select()
    h.save(PANEL,chosen)
    print(chosen["eligible_units"],chosen["eligible_sources"])
    for s in chosen["samples"]:
        print(s["sample_id"],s["group"],s["section"],s["job"]["targets"][0]["text"].replace("\n"," "))
