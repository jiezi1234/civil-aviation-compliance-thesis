"""Deterministic source-disjoint evaluation panel. No extraction or score based exclusions."""
from contextlib import closing
from collections import Counter
from difflib import SequenceMatcher
import csv
import hashlib
import json
import re
import sqlite3
import unicodedata

import caac_batch as b
import caac_plan_inputs as pp
import caac_prompt_pilot as p

OUT = p.DATA / "holdout-v1"
PANEL = p.KG / "13-独立样本清单.json"
LABELS = p.KG / "13-独立样本参考标注.json"
SEED = "caac-v1-independent-01"
# Quotas for FLFG, MHGZ and GFXWJ, respectively. Scarce strata first.
GROUPS = [
    ("技术数值", (0, 2, 0), r"(?:\d+\s*(?:米|毫米|千米|公里|英尺|度|秒|公斤|千克|％|%))"),
    ("指代", (1, 2, 2), r"前款|上述|该(?!当|项规定|条)|其所在|其所|在此情况下|以下简称|保存期"),
    ("处罚", (1, 1, 0), r"罚款|吊销|给予警告"),
    ("期限", (1, 1, 2), r"[一二三四五六七八九十百\d]+\s*(?:个)?(?:工作日|日内|小时|个月|年内|年以)"),
    ("例外或条件", (1, 1, 1), r"除外|除非|但[是，]|另有规定|的，"),
    ("多动作", (1, 1, 2), r"(?:应当|必须|不得|可以|禁止).{1,95}(?:应当|必须|不得|可以|禁止)"),
    ("普通要求", (1, 1, 2), r"应当|必须|不得|可以|禁止"),
]
SECTIONS = ("FLFG","MHGZ","GFXWJ")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(s):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s))


def family(title):
    inside = re.findall(r"《([^》]+)》", title)
    name = inside[0] if len(inside) == 1 else title
    return canonical(re.sub(r"[（(].*?[)）]|中华人民共和国|\d{4}年.*版", "", name))


def similar(x, y):
    return x in y or y in x or SequenceMatcher(None, x, y, autojunk=False).ratio() >= .82


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def article(text):
    return canonical(re.sub(r"^\s*"+pp.ARTICLE, "", text))


def save(path, value):
    raw = (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)+"\n").encode()
    if path.exists():
        require(raw == path.read_bytes(), f"Frozen data differ at {path.name}")
    else:
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open("xb") as f:
            f.write(raw)


def select():
    with closing(sqlite3.connect(pp.DB.as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute("SELECT * FROM units ORDER BY doc_version_id,unit_id")]
    source = {r["unit_id"]: r for r in rows}
    require(len(source) == len(rows) == 18222, "Corpus changed")
    prior = [j for j, _ in b.load_plan()]
    prior.extend(json.loads(line) for line in (pp.OUT/"合批对照计划.jsonl").read_text(encoding="utf8").splitlines())
    dev = [source[t["unit_id"]] for j in prior for t in j["targets"]+j["context_only"]]
    banned = {r["source_id"] for r in dev}
    banned.update(x.split(":")[0] for x in json.loads((p.DATA/"2026-12-15/sample-check.json").read_bytes()).values())
    with (p.DATA/"quality-2026-12-15/首轮人工核对.csv").open(encoding="utf-8-sig",newline="") as f:
        audit = {r["单元ID"] for r in csv.DictReader(f)}
    blocked = [r for r in rows if r["source_id"] in banned]
    files = {r["file_sha256"] for r in blocked}
    families = {family(r["title"]) for r in blocked}
    old = {article(r["body_text"]) for r in blocked}
    dev_texts = {article(r["body_text"]) for r in dev}
    titles = {r["title"] for r in rows}
    excluded = {t for t in titles if any(similar(family(t), x) for x in families)}
    pool = []
    for r in rows:
        t = r["body_text"]
        if (r["source_id"] in banned or r["unit_id"] in audit or r["file_sha256"] in files
                or r["title"] in excluded or article(t) in old or not 35 <= len(t) <= 225
                or not re.search("应当|必须|不得|可以|禁止|应[予在将当由]|罚款|责令|除外|应符合|应能",t)
                or re.search("废止|修订|修改为|自.*施行|�|[{}]", t)):
            continue
        pool.append(r)
    ix = pp.index(rows)
    results, selected, texts = [], [], []
    for group, counts, pattern in GROUPS:
        for section, count in zip(SECTIONS, counts):
            if not count:
                continue
            candidates = [r for r in pool if r["section"] == section and re.search(pattern,r["body_text"],re.S)]
            for r in sorted(candidates, key=lambda r:digest(SEED+group+r["unit_id"])):
                text = article(r["body_text"])
                name = family(r["title"])
                if (r["file_sha256"] in files or r["source_id"] in banned
                        or any(similar(name, f) for f in selected)
                        or any(similar(text, s) for s in texts+sorted(dev_texts))):
                    continue
                jobs = list(pp.plan([r],ix))
                if len(jobs)!=1 or p.route(jobs[0])=="hold":
                    continue
                job = jobs[0]
                pp.audit([r], jobs, source)
                if group=="普通要求" and p.route(job)!="direct":
                    continue
                require(digest(r["body_text"])==r["body_sha256"], "Source hash mismatch")
                sid = f"H{len(results)+1:02d}"
                job["job_id"] = "V"+sid[1:]
                info = {k:r[k] for k in ("source_id","section","file_sha256","path","url","page_start","page_end")}
                results.append(dict(sample_id=sid, group=group, job=job, route=p.route(job), **info))
                files.add(r["file_sha256"])
                banned.add(r["source_id"])
                selected.append(name)
                texts.append(text)
                count -= 1
                if not count:
                    break
            require(count==0, f"Insufficient candidates: {group} {section} {count}")
    require(len(results)==24, "Panel size")
    return dict(seed=SEED, dataset="articles-v1-2026-12-15", samples=results,
                dev_documents=len({r["source_id"] for r in dev}), prior_audit_units=len(audit),
                excluded_sources=len({r["source_id"] for r in blocked}), eligible_before_quota=len(pool))


if __name__ == "__main__":
    panel = select()
    save(PANEL, panel)
    print("Frozen",len(panel["samples"]),Counter(x["route"] for x in panel["samples"]),p.sha(PANEL.read_bytes()))
