"""Independently replay the exported development run against the pinned source windows."""
from collections import Counter, defaultdict
from contextlib import closing
import json
import sqlite3

import caac_batch as b
import caac_fact_graph as g
import caac_prompt_pilot as p


def require(cond, message):
    if not cond:
        raise ValueError(message)


def read(name):
    return json.loads((b.OUT / name).read_bytes())


def context_hits(item,job):
    q = item["quote"]
    if not q.strip() or any(q in t["text"] for t in job["targets"]):
        return []
    return [x["unit_id"] for x in job["context_only"] if q in x["text"]]


def suggest_prefix(item,seg,row):
    """Only propose an adjacent, unique literal condition or time prefix. Never assign roles."""
    span = item.get("source_span")
    if not span:
        return None
    terms = [(k,t) for k in p.LISTS for t in item[k] if t not in item["quote"]]
    if not terms or any(k not in ("conditions","times") or not t.strip() for k,t in terms):
        return None
    text = seg["text"]
    pos = span["start"] - seg["start"]
    if any(text.count(t) != 1 or t not in text[:pos] for k,t in terms):
        return None
    start = min(text.index(t) for k,t in terms)
    end = max(text.index(t)+len(t) for k,t in terms)
    if text[end:pos].strip(" ，,的　") or any(c in text[start:pos] for c in "。；！？\n"):
        return None
    suggestion = dict(item,quote=text[start:pos]+item["quote"],
                      source_span=dict(span,start=start+seg["start"]))
    try:
        g.check_fact(suggestion,row,seg)
    except (KeyError, ValueError):
        return None
    return dict(quote=suggestion["quote"],source_span=suggestion["source_span"],
                fields=sorted(set(k for k,t in terms)),review_status="pending")


def replay(job, rec, index):
    step = p.route(job)
    extra = {}
    for turn in rec["rounds"]:
        require(step and turn["step"] == step, "Step order mismatch")
        key, body = b.request(job, step, extra)
        row = index[key]
        require(key == turn["key"] and row["task"] == b.task_key(job)
                and row["step"] == step and turn["origin"] == row["state"], "Request identity mismatch")
        require(row["usage"] == turn["usage"], "Usage mismatch")
        use = turn["usage"]
        n, m = b.estimate(body)
        require(0 <= use["input"] <= n and 0 <= use["output"] <= m, "Usage outside reservation")
        if row["state"] == "success":
            require(row["spent"] == b.cost(use["input"],use["output"]), "Spend mismatch")
        else:
            require(rec["sample_id"] == "D21" and row["spent"] == 0, "Unexpected archive")
        items, issues = p.parse(job, row["reply"], step, extra.get("anchors"))
        require(items == turn["items"] and issues == turn["issues"], "Parser replay mismatch")
        if use["finish"] != "stop":
            require(rec["state"] == "incomplete" and "checked" not in rec, "Incomplete response accepted")
            step = None
        elif step == "split" and not issues:
            step, extra = "enrich",dict(anchors=p.stripped(items))
        elif issues and step != "review":
            step, extra = "review",dict(draft=p.stripped(items),issues=issues)
        else:
            require(rec["issues"] == issues, "Final issues changed")
            step = None
    if rec["state"] == "success":
        require(not step and rec["checked"] == p.audit_final(job,rec), "Audit replay mismatch")
    else:
        require("checked" not in rec, "Unfinished task marked checked")


def review_changes(records):
    """Compare only unique, unchanged anchors. Removed strings can also be legitimate corrections."""
    results = []
    for rec in records:
        if not rec["rounds"] or rec["rounds"][-1]["step"] != "review":
            continue
        before, after = rec["rounds"][-2:]
        old, new = before["items"], after["items"]
        def anchor(item):
            return item["target"], item["kind"], item["focus"]
        left, right = (Counter(map(anchor, data)) for data in (old, new))
        matches, lost = 0, []
        if before["step"] != "split":
            for i,item in enumerate(old):
                key = anchor(item)
                if left[key] != 1 or right[key] != 1:
                    continue
                matches += 1
                j = next(k for k,x in enumerate(new) if anchor(x) == key)
                removed = {k:item[k] for k in p.LISTS if item[k] and not new[j][k]}
                if removed:
                    lost.append(dict(before_index=i,after_index=j,focus=item["focus"],emptied=removed))
        results.append(dict(sample_id=rec["sample_id"],job_id=rec["job_id"],prior_step=before["step"],
                            before_count=len(old),after_count=len(new),comparable=matches,
                            emptied_fields=lost,review_status="pending"))
    return results


def audit():
    plan = b.load_plan()
    records, calls, stats = map(read, ["任务记录.json","请求明细.json","运行统计.json"])
    require(len(plan) == len(records) == stats["records"], "Incomplete plan")
    index = {c["key"]:c for c in calls if c["state"] in ("success","archive")}
    require(len(index) == sum(c["state"] in ("success","archive") for c in calls),
            "Duplicate successful call")
    spent = sum(c["spent"] for c in calls)
    held = sum(c["reserved"] for c in calls)
    require(spent/b.SCALE == stats["estimated_yuan"] and held/b.SCALE == stats["reserved_yuan"]
            and spent+held <= b.LIMIT, "Budget mismatch")
    live = [r for r in calls if r["attempt"]]
    require(sum((r["usage"] or {}).get("input",0) for r in live) == stats["input_tokens"] and
            sum((r["usage"] or {}).get("output",0) for r in live) == stats["output_tokens"], "Token mismatch")
    rpm = max((sum(t["started"]-60 < r["started"] <= t["started"] for r in live) for t in live), default=0)
    require(rpm <= 20, "RPM over cap")
    files = set()
    samples = defaultdict(list)
    facts = []
    scope = Counter()
    classes = Counter()
    issues = Counter()
    corrections = Counter()
    steps = Counter()
    statuses = Counter()
    used = set()
    with closing(sqlite3.connect((p.DATA/g.DATASET/"corpus.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        for (job,sample),rec in zip(plan,records):
            require(rec["job_id"] == job["job_id"] and rec["sample_id"] == sample and
                    rec["prompt_sha256"] == b.PROMPT_SHA and rec["review_status"] == "pending",
                    "Task metadata mismatch")
            replay(job,rec,index)
            used.update(r["key"] for r in rec["rounds"])
            steps.update(r["step"] for r in rec["rounds"])
            checked = rec.get("checked",{})
            state = checked.get("status",rec["state"])
            statuses[state] += 1
            samples[sample].append(state)
            issues.update(i.split(":")[-1] for i in checked.get("issues",[]))
            corrections.update(c["rule"] for c in checked.get("corrections",[]))
            seg = job["targets"][0]
            row = db.execute("SELECT * FROM units WHERE unit_id=?",(seg["unit_id"],)).fetchone()
            file = p.DATA/"2026-12-15"/row["path"]
            if row["file_sha256"] not in files:
                require(p.sha(file.read_bytes()) == row["file_sha256"], "PDF or HTML changed")
                files.add(row["file_sha256"])
            for i, item in enumerate(checked.get("items",[])):
                classes[item["kind"]] += 1
                # Span support, attribute support and semantic responsibility are separate checks.
                try:
                    require(item["target"] == "T1","Wrong target")
                    g.check_fact(item,row,seg)
                    evidence = "fields_located"
                except (KeyError,ValueError):
                    evidence = "quote_only" if item.get("source_span") else "unlocated"
                context = context_hits(item,job)
                if context:
                    evidence = "context_only"
                suggestion = suggest_prefix(item,seg,row) if evidence == "quote_only" else None
                scope[evidence] += 1
                flags = [s for s in checked["issues"] if s.startswith(f"{i}:") or not s.partition(":")[0].isdigit()]
                facts.append(dict(sample_id=sample,job_id=rec["job_id"],index=i,review_status="pending",
                                  title=seg["title"],label=seg["label"],unit_id=seg["unit_id"],
                                  source_path=row["path"],file_sha256=row["file_sha256"],
                                  pages=[row["page_start"],row["page_end"]],status=state,
                                  evidence=evidence,issues=flags,fact=item,
                                  readonly_sources=context,prefix_suggestion=suggestion))
    require(used == index.keys(), "Unused successful calls")
    summary = Counter("unfinished" if any(s not in ("candidate","needs_review") for s in states)
                      else "needs_review" if "needs_review" in states else "candidate"
                      for states in samples.values())
    return dict(articles=summary,windows=statuses,steps=steps,files=len(files),facts=len(facts),
                kinds=classes,evidence=scope,issues=issues,corrections=corrections,peak_rpm=rpm,
                prefix_suggestions=sum(bool(r["prefix_suggestion"]) for r in facts),
                sources={s:p.sha((b.OUT/s).read_bytes()) for s in ("任务记录.json","请求明细.json","运行统计.json")}),facts



def worksheet(facts):
    labels = {"unlocated":"引文定位失败","quote_only":"字段需回查","fields_located":"原词可定位",
              "context_only":"仅见于只读上下文，隔离"}
    lines = ["# 开发集事实与证据工作单", "",
             "按样本与输入单元排列。序号从零起算，字符区间不含右端。所有结果均待核。",
             "原词可定位仅表示引文与非空字段有字面依据，语义和覆盖范围仍需检查。", "",
             "[运行统计](./运行统计.json)　[逐轮记录](./任务记录.json)　[证据明细](./候选事实.jsonl)", ""]
    prev = None
    for row in sorted(facts,key=lambda r:(r["sample_id"],r["job_id"],r["index"])):
        if prev != row["job_id"]:
            page = row["pages"][0]
            link = "../2026-12-15/"+row["source_path"]+(f"#page={page}" if page else "")
            lines.extend([f'## {row["sample_id"]}　{row["job_id"]}　[{row["title"]} · {row["label"]}]({link})',""])
            prev = row["job_id"]
        f = row["fact"]
        span = f.get("source_span")
        coord = f'[{span["start"]}, {span["end"]})' if span else "未定位"
        lines += [f'**{row["index"]}　{f["kind"]} · {f["focus"]}**　{labels[row["evidence"]]}　{coord}',"",
                  "> "+f["quote"].replace("\n","\n> "),""]
        desc = ["**"+k+"**　"+"、".join(f[field]) for field,k in zip(
            p.LISTS,["主体","接收方或对象","材料","条件","例外","时间","限定"]) if f[field]]
        if f["uncertain"]:
            desc.append("**模型疑点**　"+f["uncertain"])
        if row["issues"]:
            desc.append("**程序提示**　"+"、".join(row["issues"]))
        if row["prefix_suggestion"]:
            desc.append("**建议补全引文，待核**　"+row["prefix_suggestion"]["quote"])
        if desc:
            lines += ["　".join(desc),""]
    return "\n".join(lines).encode()


if __name__ == "__main__":
    summary, facts = audit()
    b.write_json(b.OUT/"复核变更.json",review_changes(read("任务记录.json")))
    b.write_json(b.OUT/"校验统计.json",summary)
    (b.OUT/"候选事实.jsonl").write_bytes("".join(b.encode(x)+"\n" for x in facts).encode())
    for name,accepted in [("原词可定位",True),("证据待查",False)]:
        (b.OUT/(name+".jsonl")).write_bytes("".join(
            b.encode(x)+"\n" for x in facts if (x["evidence"]=="fields_located")==accepted).encode())
    (b.OUT/"证据工作单.md").write_bytes(worksheet(facts))
    print(b.encode(summary))
