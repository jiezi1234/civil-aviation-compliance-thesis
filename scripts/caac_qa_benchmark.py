"""Development-only QA evaluation: direct source retrieval, field queries, paths, abstention."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from copy import deepcopy

import caac_evidence_gate as gate
import caac_qa_paths as paths
import caac_readiness_audit as old
from caac_evidence_gate import cp, sg, ox, read, pack, ensure

RESULT = sg.OUT / "问答路径实测.json"
SHEET = cp.pilot.PANEL.parent / "34-问答路径与风险样例.md"
NEO = sg.OUT / "Neo4j事务核验.json"
LEGACY = cp.pilot.OLD / "候选子图.json"
LEGACY_SHA = "dbe2a0b7adb8d2feb4d37ba168ddb421be9019d2dd61f2918c041e25f893f0b0"
FIELD_NAMES = dict(actors="谁负责或实施", recipients="向谁或对谁", materials="涉及哪些材料",
                   conditions="须满足哪些条件", exceptions="有哪些例外", times="何时履行")
STAGES = ("old_graph","old_all_anchored","preview")


def compare(want, found):
    if found is None:
        return "no_action"
    if not found:
        return "no_value"
    left, right = Counter(map(tuple,want)), Counter(map(tuple,found))
    if left==right:
        return "exact"
    if left & right:
        return "partial_or_extra"
    return "mismatch"


def summarize(counts):
    total = sum(counts.values())
    shown = total-counts["no_action"]-counts["no_value"]
    return dict(total=total, available=shown, exact=counts["exact"], partial_or_extra=counts["partial_or_extra"],
                mismatch=counts["mismatch"], no_action=counts["no_action"], no_value=counts["no_value"],
                coverage=round(shown/total,6) if total else None,
                success=round(counts["exact"]/total,6) if total else None,
                exact_given_answer=round(counts["exact"]/shown,6) if shown else None)


def old_views(db, refs, cases):
    ensure(sg.file_sha(LEGACY)==LEGACY_SHA, "Old preview changed")
    projection = old.projection(read(LEGACY),cases,read(cp.pilot.OLD / "分阶段评分.json")["graph"],refs)
    published = {}
    for case in cases:
        sid = case["sample_id"]
        uid = case["job"]["targets"][0]["unit_id"]
        for event in projection["visible"].get(sid,[]):
            key = (uid,event["kind"],tuple(event["focus"]))
            ensure(key not in published, "Duplicate event")
            published[key] = event
    samples, current = cp.generate()
    ensure(current == read(cp.GRAPH), "Preview differs from extraction")
    baseline = deepcopy(samples)
    for records in baseline.values():
        for r in records:
            r["draft"] = r["original"]
            r["change"] = None
    same_boundary = gate.Preview(db,cp.project(db,baseline))
    return published, same_boundary


def evaluate(db):
    ensure(sg.file_sha(cp.pilot.direct.v.LABELS)==cp.pilot.direct.base.LABEL_SHA, "Unsealed labels")
    cases = read(cp.pilot.PANEL)["samples"]
    refs = read(cp.pilot.direct.v.LABELS)["samples"]
    view = gate.load(db)
    admitted, old_all = old_views(db,refs,cases)
    totals = {k:defaultdict(Counter) for k in STAGES}
    absence = {k:Counter() for k in STAGES}
    outcomes, queries, sources = Counter(), [], []
    def by_stage(idx):
        found = dict(old_graph=admitted.get(idx))
        for k, graph in (("old_all_anchored",old_all),("preview",view)):
            node = graph.find(*idx)
            found[k] = node["event"] if node else None
        return found
    for case,ref in zip(cases,refs,strict=True):
        sid, uid = ref["sample_id"], ref["unit_id"]
        ensure(sid==case["sample_id"] and uid==case["job"]["targets"][0]["unit_id"],"Pair changed")
        target = case["job"]["targets"][0]
        row = sg.get_clause(db,uid)
        source = sg.lookup(db,target["label"],title=target["title"])
        ok = (source["status"]=="source_only" and source["evidence"]["unit_id"]==uid
              and source["evidence"]["doc_version_id"]==target["doc_version_id"]
              and source["evidence"]["span"]==[0,len(target["text"]),target["text"]]
              and source["evidence"]["body_sha256"]==ref["body_sha256"])
        sources.append(dict(case=sid,unit_id=uid,ok=ok))
        ensure(row["body_text"]==target["text"],"Body mismatch")
        for gold in ref["reference"]:
            idx = uid, gold["kind"], tuple(gold["focus"])
            observed = by_stage(idx)
            sg.span(row["body_text"],*gold["focus"])
            for field in ox.FIELDS:
                want = gold[field]
                values = {k: v[field] if v else None for k,v in observed.items()}
                # Also exercise the protected route on empty expected fields. Never turn unknown into "none".
                protected = gate.answer(view,*idx,field)
                ensure(protected.get("citation",{}).get("unit_id")==uid, "Wrong fallback evidence")
                outcomes[protected["status"]] += 1
                if not want:
                    for stage, v in values.items():
                        absence[stage]["empty_reference"] += 1
                        absence[stage]["extra_nonempty"] += int(bool(v))
                    continue
                for v in want:
                    sg.span(row["body_text"],*v)
                checks = {k: compare(want,v) for k,v in values.items()}
                for stage, result in checks.items():
                    totals[stage][field][result]+=1
                    totals[stage]["overall"][result]+=1
                item = view.find(*idx)
                if item:
                    proof = item["evidence"][field]
                    ensure([view.graph["spans"][p["span"]]["span"] for p in proof]==values["preview"],
                           "Incomplete returned proof")
                else:
                    proof = []
                queries.append(dict(sample=sid, unit_id=uid, action=gold["focus"], kind=gold["kind"],
                               question=f"《{row['title']}》{row['label']}的“{gold['focus'][2]}”{FIELD_NAMES[field]}？",
                               field=field, expected=want, values=values, checks=checks, evidence=proof,
                               protected=protected["status"], reason=protected["reason"]))
    ambiguous = db.execute("""SELECT title,label FROM evidence GROUP BY title,label HAVING count(*)>1""").fetchall()
    blocked = 0
    for title, label in ambiguous:
        r = sg.lookup(db,label,title=title)
        blocked += int(r["status"]=="ambiguous" and len(r["candidates"])>1 and "evidence" not in r)
    metrics = {k:{field:summarize(counts) for field,counts in stage.items()} for k,stage in totals.items()}
    safeguard = dict(outcomes=outcomes, answered=outcomes["supported"],
                     coverage_on_positives=round(sum(x["protected"]=="supported" for x in queries)/len(queries),6),
                     supported_accuracy=None, ready=False)
    return dict(retrieval=dict(panel=sources, direct_hits=sum(r["ok"] for r in sources),
                               ambiguous_cases=len(ambiguous), ambiguous_blocked=blocked),
                protected=safeguard, questions=queries, metrics=metrics, empty_field_checks=absence,
                graph_sha=gate.GRAPH_SHA, source_sha=gate.SOURCE_SHA, labels_sha=cp.pilot.direct.base.LABEL_SHA,
                path_regression=paths.probes(db), independent_test=False, distribution="development_Q")


def verify_neo(result):
    report = read(NEO)
    ensure(report["graph_sha"]==result["graph_sha"] and report["source_sha"]==result["source_sha"]
           and report["rolled_back"] and report["remaining_nodes"]==0 and
           report["verified_source_paths"]==18222, "Missing or outdated transaction check")
    for item in result["path_regression"]["positive"]:
        target = item["path"]
        if target["ordered"][0]!="start":
            continue
        observed = report["paths"][str(item["depth"])]
        ensure([paths.VERSIONS[x][0] for x in target["ordered"]]==observed["path"] and
               [e["kind"] for e in target["steps"]]==observed["kinds"] and
               [[gate.fingerprint(v) for v in e["evidence"]] for e in target["steps"]]==observed["evidence"],
               "Neo4j and evidence store disagree")
    return sg.file_sha(NEO)


def format_sheet(r, records):
    z = r["path_regression"]
    text = ["# 34　问答路径与风险样例", "", "[返回评价方案](../34-合规问答质量评价与发布条件.md)。"
            "以下为条文集 v1 的定位测试。示例已知检索入口和待核路径，不用于判断现时适用性。",
            "", "## 证据定位", "",
            "涉及外来物的跨条问题假设事件已确认、达到报告标准并判为紧急事件，且不涉及空管单位特别情形。"
            "默认地点为境内。切换为境外、系统停用或恢复时，使用对应事实。完整输入保存在[测试记录]"
            "(../../../../data/caac/graph-foundation-v1/问答路径实测.json)。", "",
            "| 开发问题 | 路径 | 返回的原文或提取值 | 结果 |", "| --- | --- | --- | --- |"]
    for example in z["positive"]:
        path = example["path"]
        via = " → ".join(f'[{k}]({records[k]["url"]})' for k in path["ordered"])
        text.append(f'| {example["question"]} | {via} | {path["answer"]} | '
                    + ("定位成功" if example["checked"] else "待查") + " |")
    text += ["", "### 路径键对应的来源", "", "| 路径键 | 固定来源 | 条号 | 文件版本 |", "| --- | --- | --- | --- |"]
    for key, row in records.items():
        text.append(f'| {key} | {row["title"]} | {row["label"]} | {row["doc_version_id"]} |')
    text += ["", "## 不能据此给出结论的场景", "", "| 情形 | 停止原因 | 结果 |", "| --- | --- | --- |"]
    for x in z["negative"]:
        text.append(f'| {x["question"]} | {x["actual"]["status"]} | '
                    + ("已拦截" if x["checked"] else "待查") + " |")
    text += ["", "## 字段查询中仍有缺漏或多报的结果", "",
             "只列出新预览已返回值、但与参考不完全相同的字段。缺动作和缺值的全部明细见测试记录。"
             "起点按零开始，偏移基于入集正文。", "",
             "| 样本 | 动作 | 需求 | 参考片段 | 预览片段 |", "| --- | --- | --- | --- | --- |"]
    show = lambda row: "、".join(f"{s[2]} @{s[0]}" for s in row).replace("\n"," ").replace("|","｜")
    for x in r["questions"]:
        if x["checks"]["preview"] in ("partial_or_extra","mismatch"):
            text.append(f'| {x["sample"]} | {show([x["action"]])} | {FIELD_NAMES[x["field"]]} | '
                        f'{show(x["expected"])} | {show(x["values"]["preview"])} |')
    return "\n".join(text) + "\n"


if __name__ == "__main__":
    with closing(sg.readonly()) as conn:
        result = evaluate(conn)
        RECORDS, _ = paths.evidence(conn)
    result["neo_sha"] = verify_neo(result)
    sg.save(RESULT,result)
    SHEET.write_bytes(format_sheet(result, RECORDS).encode())
    print(pack({k:v["overall"] for k,v in result["metrics"].items()}))
    print(pack(result["protected"]), pack(result["empty_field_checks"]))
    print(pack({k:[v[t]["exact"] for t in ox.FIELDS] for k,v in result["metrics"].items()}))
