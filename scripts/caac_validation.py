"""Pre-registered, file-disjoint challenge panel for the frozen v3/v4 extractors."""
import csv
import json
import re
from collections import Counter
from contextlib import closing
import sqlite3
import caac_holdout as h
import caac_actions as a

p, pp = h.p, h.pp
OUT = p.DATA/"validation-v5"
PANEL = p.KG/"20-独立验证样本清单.json"
LABELS = p.KG/"20-独立验证参考预标注.json"
LOCK = p.KG/"20-评估冻结清单.json"
SEED = "caac-roles-v4-doc-holdout-20261217"
# Earlier examples in discussion, scripts and input/graph templates.
EXTRA = {"caac-flfg-20151029_2784", "caac-mhgz-20151102_8487", "caac-mhgz-20240313_223201"}
TIME = r"(?:[零〇一二两三四五六七八九十百千万\d]+\s*(?:个\s*)?(?:工作日|日历日|日|小时|个月|年|周|分钟)|立即|及时|定期)"
GROUPS = [
    ("例外", (1,1,2), r"除外|除非|另有规定|但[^。；]*不适用"),
    ("协作", (1,2,1), r"会同|配合|协助|协同|共同"),
    ("处罚", (1,1,0), r"罚款|吊销|给予警告|责令"),
    ("多时间", (0,2,2), TIME+r".{0,125}?"+TIME),
    ("多动作或列举", (0,2,2), r"(?:应当|必须|不得|可以|禁止).{2,100}?(?:应当|必须|不得|可以|禁止|并|[；;]|\n[（(])"),
    ("普通短条", (1,2,3), r"应当|必须|不得|可以|禁止"),
]
# Four FLFG, ten MHGZ, ten GFXWJ. Total 24.
FILES = ("caac_actions caac_action_scope caac_action_links caac_action_run caac_action_eval "
         "caac_role_candidates caac_role_time caac_role_scope caac_role_links caac_role_run caac_role_eval "
         "caac_prompt_pilot caac_flash caac_batch caac_fact_graph caac_fact_guard caac_evidence_links "
         "caac_context caac_context_eval caac_technical caac_holdout caac_holdout_run caac_holdout_score "
         "caac_plan_inputs caac_validation caac_validation_run caac_validation_eval").split()


def select():
    with closing(sqlite3.connect(pp.DB.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows=[dict(v) for v in db.execute("select * from units order by unit_id")]
    source={r["unit_id"]:r for r in rows}
    h.require(len(source)==18222,"Unexpected corpus version")
    dev=[j for j, _ in h.b.load_plan()]
    dev.extend(json.loads(line) for line in (pp.OUT/"合批对照计划.jsonl").read_text(encoding="utf8").splitlines())
    dev.extend(s["job"] for s in json.loads(h.PANEL.read_bytes())["samples"])
    used=[source[t["unit_id"]] for j in dev for t in j["targets"]+j["context_only"]]
    banned={r["source_id"] for r in used} | EXTRA
    banned.update(x.split(":")[0] for x in json.loads((p.DATA/"2026-12-15/sample-check.json").read_bytes()).values())
    banned.update(json.loads(x)["source_id"] for x in p.SAMPLES.read_text(encoding="utf8").splitlines())
    with (p.DATA/"quality-2026-12-15/首轮人工核对.csv").open(encoding="utf-8-sig",newline="") as f:
        audit={r["单元ID"] for r in csv.DictReader(f)}
    blocked=[r for r in rows if r["source_id"] in banned]
    files={r["file_sha256"] for r in blocked}
    families={h.family(r["title"]) for r in blocked}
    old={h.article(r["body_text"]) for r in blocked}
    excluded={t for t in {r["title"] for r in rows} if any(h.similar(h.family(t),x) for x in families)}
    pool=[]
    for r in rows:
        t=r["body_text"]
        if (r["title"] in excluded or r["file_sha256"] in files or r["source_id"] in banned
                or r["unit_id"] in audit or h.article(t) in old or not 35<=len(t)<=205
                or not re.search("应当|必须|不得|可以|禁止|罚款|责令|除外|应符合|应能",t)
                or re.search("废止|修订|修改为|自.*施行|�|[{}]|枪支|武器|爆炸物",t)):
            continue
        pool.append(r)
    ix=pp.index(rows)
    blocked_ids=sorted(banned)
    previous=sorted({h.article(r["body_text"]) for r in used})
    chosen, names, texts = [], [], []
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
                sid=f"G{len(chosen)+1:02d}"
                job["job_id"]="B"+sid
                h.require(h.digest(r["body_text"])==r["body_sha256"],"Text drift")
                keys=("source_id","section","file_sha256","url","path","page_start","page_end")
                chosen.append(dict(sample_id=sid,group=group,job=job,route=route,
                                   **{k:r[k] for k in keys}))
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


def main():
    panel=select()
    h.save(PANEL,panel)
    print(len(panel["excluded_sources"]),panel["eligible_units"],panel["eligible_sources"])
    for s in panel["samples"]:
        seg=s["job"]["targets"][0]
        print(s["sample_id"],s["group"],s["section"],seg["title"],seg["text"].replace("\n"," "))


if __name__=="__main__":
    main()
