"""File-disjoint, stratum-constrained assignment. Only sources and frozen exclusion indices as inputs."""
from collections import Counter
from contextlib import closing
from difflib import SequenceMatcher
from functools import lru_cache
import json
from pathlib import Path
import re

import caac_whole_transfer_panel as w
import caac_general_sources as src
from caac_general_lock import ROOT, SEED, CODE, PLAN, ctx, ensure, sg

reserve = w.panel.reserve
family, article = reserve.h.family, reserve.h.article
FILTERS = PLAN["sampling"]["aims"]
PANEL = ROOT / "03-独立文件清单.json"
PACKETS = ROOT / "03-证据包.json"
PROTOCOL = ROOT / "03-抽样规则.json"
BLOCK = ROOT / "03-隔离与筛查.json"
INPUTS = (PROTOCOL, BLOCK, PANEL, PACKETS)
HISTORICAL = (sg.RAW / "manifest.jsonl", sg.RAW / "originals.sha256",
              sg.ART / "条文集.jsonl", reserve.MANIFEST, w.panel.PANEL, w.vp.V, w.DEST)
ACTIVE = re.compile("应当|应(?!急|用|变|对)|不得|禁止|必须|需要|可以|有权|负责|须|方可|可(?=由|向|按|在|以|对)|由[^。]{2,32}(?:实施|决定|组织|办理|处理)|处以|责令")
REPEAT = re.compile("报送|报告|提交|提供|申请|审核|审批|审查|核实|检查|进行|制定|执行|办理|通知|公布|发布|使用|建设|采取|组织|实施|负责|委托|委派|开展|颁发|停用|注销|撤销|受理|记录|改正|处罚|飞行|缴纳|整改|保护|运输|管理|维修")
LIMIT = re.compile(r"有下列|下列情形|具有以下|之一|同时符合|逾期|如果|违反|未按|未经|但[是，、]|情节|(?<!同)时[，、]|的[，,]|[后前][，,]|[（(][一二三四五六七八九][）)]")
RISKS = ["许可与义务", "委派和执行主体", "例外范围", "同名动作", "多层条件", "说明或无动作"]
MIN_LEN, MAX_LEN = 30, 330
TARGET = {src.BUREAU:3, src.OTHER:2}
assert RISKS == FILTERS


def traits(text):
    """Observable cues only. The actual reference can contain more or fewer actions."""
    active = ACTIVE.search(text)
    counts = Counter(REPEAT.findall(text))
    cues = [
        re.search("可以|方可|有权|可(?:由|向|按|在|以|对|委托|申请|直接)",text),
        re.search("委托|受托|委派|指定|指派|委任|授权|派出|责令|委派|安排[^，。]{0,12}(?:人|单位)|由[^，。]{2,18}负责",text),
        re.search("除外|另有规定|不适用|不包括|除[^，。]{1,28}外|但(?:是|[，,])|但[^，。]{1,12}(?:不得|应当|可以)",text),
        active and any(n>=2 for n in counts.values()),
        active and len(LIMIT.findall(text))>=2,
        not active and re.search("所称|是指|适用|为了|本(?:办法|条例|细则|规定|规则|实施办法)依据", text),
    ]
    return [v for v, has in zip(RISKS, cues, strict=True) if has]


def qualified(text):
    return MIN_LEN <= len(text) <= MAX_LEN and text.endswith("。") and not re.search(
        r"[\uFFFD\uE000-\uF8FF]|[─—-]{2,}|1[3-9]\d{9}|@|[（(]附表|[表图]\d|://|\d{8,}", text)


def similar(a, b):
    return bool(a and b) and (reserve.near(a,b) or reserve.near(b,a))


def historical():
    ensure(sg.file_sha(sg.ART/"条文集.jsonl") == sg.SNAPSHOT, "Changed historical articles")
    with closing(sg.readonly()) as db:
        ensure(sg.logical_sha(db) == ctx.gate.SOURCE_SHA, "Evidence graph changed")
    pool, seen, earlier = reserve.population()
    reserved = w.panel.excluded()
    prior = reserved + ctx.read(w.panel.PANEL)["entries"] + ctx.read(w.vp.V)["entries"] + ctx.read(w.DEST)["entries"]
    locked = {x["source_id"] for x in prior}
    hashes = {x["file_sha256"] for x in prior}
    titles = {family(x["title"]) for x in pool if x["source_id"] in locked}
    ensure(len(locked) == len(titles) == 171 and len(ctx.read(reserve.MANIFEST)["entries"]) == 120, "Isolation changed")
    left = [r for r in pool if r["source_id"] not in locked and r["file_sha256"] not in hashes]
    fresh = [r for r in left if not any(similar(family(r["title"]),t) for t in titles)]
    ensure(len(fresh)==9 and len({r["source_id"] for r in fresh})==8, "Old pool changed")
    old = [json.loads(line) for line in HISTORICAL[0].read_bytes().splitlines()]
    names = {family(d["title"]) for d in old} - {""}
    files = {line.split()[0] for line in HISTORICAL[1].read_text(encoding="utf-8").splitlines() if line}
    files.update(p["sha256"] for d in old for p in d["documents"] if p.get("sha256"))
    published = {d["publication_url"] for d in old}
    articles = [json.loads(line) for line in HISTORICAL[2].read_bytes().splitlines()]
    corpus = {article(row["body_text"]) for row in articles} - {""}
    all_text = {t for t in corpus if len(t) >= 20} | {t for t in seen if t}
    audit = dict(old_graph=ctx.gate.SOURCE_SHA, historical_articles=len(articles), corpus_normalized=len(corpus),
                 publications=len(old), carriers_and_pages=len(files), historical_titles=len(names),
                 already_touched=len(earlier), past_reviews_and_reserves=len(locked), qa_families=120,
                 unused_before_near_titles=len(left), residual_policy="全部排除，主验证只取库外独立原件",
                 residual=[{k:r[k] for k in ("unit_id","title","file_sha256","body_sha256","flags","label")}
                           for r in sorted(fresh,key=lambda v:v["unit_id"])],
                 historic_inputs={p.name:sg.file_sha(p) for p in HISTORICAL})
    return audit, (names, files, published, corpus, all_text)


class CopyIndex:
    """Exact/containment plus symmetric SequenceMatcher. Character counts only rule out impossible matches."""
    def __init__(self, texts):
        self.items = [(s, Counter(s)) for s in sorted(set(texts)) if s]

    @lru_cache(maxsize=1000)
    def overlaps(self, query):
        q = Counter(query)
        for old, c in self.items:
            if query in old or old in query:
                return True
            total = len(query)+len(old)
            if 200 * min(len(query),len(old)) < 82 * total:
                continue
            if 200 * sum(min(n,c.get(k,0)) for k,n in q.items()) < 82 * total:
                continue
            if similar(query,old):
                return True
        return False


def clusters(papers, names, files, published, status):
    labels = {}
    for k, p in papers.items():
        forms = sorted({family(p["name"]), family(p["listed"])})
        if p["sha"] in files or p["page"] in published or p["url"] in published:
            status[k] = "库内原件或链接重复"
        elif "" in forms or any(similar(s,t) for s in forms for t in names):
            status[k] = "库内同名或近名文件"
        else:
            labels[k] = forms
    ids = {k:k for k in labels}
    for a in sorted(labels):
        for b in sorted(labels):
            if a >= b:
                continue
            if papers[a]["sha"]==papers[b]["sha"] or any(similar(x,y) for x in labels[a] for y in labels[b]):
                old, new = max(ids[a], ids[b]), min(ids[a], ids[b])
                ids = {k: new if v==old else v for k,v in ids.items()}
    return ids


def order(tag):
    return sg.digest(str(SEED)+"/"+tag)


def assignment(options, families):
    """Maximum bipartite matching of one document family to one requested quota slot."""
    slots = [(origin,kind,i) for origin,n in TARGET.items() for kind in FILTERS for i in range(n)]
    def choose(phase):
        edges = {}
        for slot in slots:
            origin, kind, i = slot
            vals = [(k,r) for k,r,group in options if kind in group and (phase or group[kind]==origin)]
            vals.sort(key=lambda pair: (group_origin[pair[0]]!=origin,
                        order(kind+str(i)+pair[1]["unit_id"])))
            edges[slot] = vals
        assigned = {}
        def take(slot, tried):
            for key, row in edges[slot]:
                fid = families[key]
                if fid in tried:
                    continue
                tried.add(fid)
                if fid not in assigned or take(assigned[fid][0], tried):
                    assigned[fid] = (slot,key,row)
                    return True
            return False
        for s in sorted(slots,key=lambda slot:(len({families[k] for k,_ in edges[slot]}),slot)):
            take(s,set())
        return sorted(assigned.values())
    group_origin = {k:next(iter(v.values())) for k,_,v in options}
    pairs = choose(False)
    return pairs if len(pairs)==len(slots) else choose(True)


def plan():
    return dict(study=src.STUDY, manifest=src.INDEX_SHA, seed=SEED, per_stratum=TARGET, strata=FILTERS,
                lengths=[MIN_LEN,MAX_LEN], protocol="各层先按来源配额作最大匹配。若不足，允许跨来源补齐该层。文件族只取一次。",
                source="只取原库之外的独立文件。完整条号、结尾句号、连续文字、无个人联系信息。原库剩余仅作筛查。",
                similarity="标题取括号版本归一化，含子串或双向SequenceMatcher任一>=0.82连通归族。正文全库去重，长度不少于20的旧条或曾见文本作近似与包含检查。上下文同查。",
                inputs={p.name:sg.file_sha(p) for p in [Path(__file__), CODE/"caac_general_sources.py",*HISTORICAL]})


def select():
    papers, rows, status = src.collect()
    audit, old = historical()
    names, files, published, corpus, known = old
    families = clusters(papers,names,files,published,status)
    search = CopyIndex(known)
    opts = []
    for k in sorted(families):
        for r in rows[k]:
            t = r["body_text"]
            if qualified(t) and len(article(t))>=20 and (matched := traits(t)):
                opts.append((k,r,dict.fromkeys(matched,papers[k]["channel"])))
    audit.update(carriers=status, parsed=len(rows), articles=sum(map(len,rows.values())),
                 eligible_titles=len(families), independent_clusters=len(set(families.values())),
                 clusters=families, eligible_cues=len(opts),
                 cues={kind:len({families[k] for k,r,g in opts if kind in g}) for kind in FILTERS})
    marked, rejected = {}, {}
    with src.repository(papers, rows) as db:
        while True:
            selected = assignment([o for o in opts if o[1]["unit_id"] not in rejected], families)
            cases, entries, checked, fail = {}, [], [], False
            for slot,k,r in selected:
                uid = r["unit_id"]
                if uid not in marked:
                    marked[uid] = src.packet(db,uid)
                case = marked[uid]
                terms = [article(c["span"][2]) for c in [case["T"], *case["context"].values()]]
                if any(not t or t in corpus or search.overlaps(t) for t in terms):
                    rejected[uid] = "正文或上下文与历史近似"
                elif any(similar(t,v) for t in terms for v in checked):
                    rejected[uid] = "与已选文件正文或上下文近似"
                else:
                    sid = "G%02d" % (len(entries)+1)
                    p = papers[k]
                    entries.append(dict(id=sid, source=k, family=families[k], file_sha=p["sha"],
                           title=p["name"], channel=p["channel"], page=p["page"], url=p["url"],
                           stratum=slot[1], cues=traits(r["body_text"]), original_quota=slot[0],
                           unit_id=uid, label=r["label"], size=len(r["body_text"]), trace=r["trace"],
                           body_sha256=r["body_sha256"], context=list(case["context"])))
                    cases[sid] = case
                    checked.extend(terms)
                    continue
                fail=True
            if not fail:
                break
    ensure(len(entries)==len({x["family"] for x in entries})==len({x["file_sha"] for x in entries}),
           "Non-independent targets")
    audit["rejected"] = rejected
    audit["selected"] = {x["source"]:x["id"] for x in entries}
    panel = dict(program=src.STUDY, sources=src.INDEX_SHA, selection=sg.digest(sg.pack(plan())),
                 entries=entries, families=len(entries), full_context_checks=True, authority="source_only")
    return audit,panel,cases


def prepare(write=False):
    protocol = plan()
    if write and not PROTOCOL.exists():
        ensure(not any(x.exists() for x in INPUTS[1:]) and not list(ROOT.glob("0[4-9]-*")), "Late sample lock")
        ctx.freeze(PROTOCOL, protocol)
    ensure(ctx.read(PROTOCOL)==protocol, "Selection code changed")
    audit, panel, cases = select()
    for p, data in zip(INPUTS[1:],(audit,panel,cases),strict=True):
        if write:
            ctx.freeze(p,data)
        ensure(ctx.read(p)==data, "Sample changed: "+p.name)
    return audit,panel,cases


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--freeze",action="store_true")
    result, panel, cases=prepare(parser.parse_args().freeze)
    print({k:result[k] for k in ("parsed","articles","eligible_titles","independent_clusters","eligible_cues","cues")})
    print("cases",len(cases), "rejected",len(result["rejected"]), "sources",
          Counter(e["channel"] for e in panel["entries"]))
    print({f.name:sg.file_sha(f) for f in INPUTS})
