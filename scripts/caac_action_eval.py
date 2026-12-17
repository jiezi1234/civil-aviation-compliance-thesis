"""Deterministic offline regression. The reference is used only for scoring."""
import asyncio
from collections import Counter
from contextlib import closing
import json
import sqlite3

import caac_action_run as run
import caac_action_links as links
import caac_context_eval as baseline

flash, p, batch, score = run.flash, run.p, run.batch, baseline.score
OUT = run.OUT
SHEET = p.KG / "17-动作与分组逐条回归.md"


def read(path):
    return json.loads(path.read_bytes())


def regression(labels, bundle):
    stats, details = baseline.stats(labels, bundle["facts"], bundle["spans"])
    pairs = baseline.context_scores(bundle["references"], bundle["spans"], labels)
    baseline.distinguish_reference_metrics(stats, details, pairs)
    return stats, details


def positions(labels, rows):
    expected, actual = [], []
    for label, row in zip(labels["samples"], rows, strict=True):
        sid = label["sample_id"]
        if sid != row["sample_id"]:
            raise ValueError("Unaligned samples")
        expected.extend((sid, tuple(e["focus"])) for e in label["reference"])
        actual.extend((sid, tuple(e["focus"])) for e in row["predicted"])
    return score.compare(expected, actual)


def write_sheet(old, new, records, bundle, preview):
    def pct(row, field):
        x = row["scores"][field]["f1"]
        return "—" if x is None else f"{x:.1%}"
    lines = ["# 附件 17　动作与分组逐条回归", "",
             "[设计](../16-动作拆分与动作边界标准化设计.md)　[实施结果](../17-动作拆分与边界标准化实现及回归.md)　"
             "[逐项评分](../../../../data/caac/actions-v3/评分差异.json)　[分组和证据](../../../../data/caac/actions-v3/关联结果.json)", "",
             "每格为旧版 Flash → 新版 Flash 的 F1。横线表示没有分母。动作列要求原文区间、词和类别同时一致。"
             "组内字符位置从条文首字起计为 0，区间左闭右开。预览只展示有证据支持的候选。", "",
             "| 样本 | 动作 | 主体 | 角色 | 时间 | 接收方 | 模型步骤 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for x, y, rec in zip(old, new, records, strict=True):
        scores = [pct(x, k)+" → "+pct(y, k) for k in ("action","actors","relation","times","recipients")]
        steps = " → ".join(r["step"] for r in rec["rounds"])
        lines.append("| "+" | ".join([y["sample_id"], *scores, steps])+" |")
    lookup = {f["action"]["action_id"]: f for f in bundle["facts"] if "action" in f}
    lines.extend(["", "## 动作组和条件组", "",
                  "| 样本 | 组合含义 | 成员及起点 | 原文连接或条件 | 进入预览 |",
                  "| --- | --- | --- | --- | --- |"])
    for gid, g in bundle["groups"].items():
        members = [lookup[k] for k in g["members"]]
        desc = "、".join(f'{m["fact"]["focus"]}({m["action"]["focus"]["start"]})' for m in members)
        glue = " / ".join(t["text"].replace("\n"," ") for t in g["alternatives"] or g["connectors"])
        meaning = {"any":"任选或满足其一", "forbid_each":"各项均禁止", "all":"并列",
                   "permitted":"并列许可", "unresolved":"组合待核"}[g["logic"]]
        label = "条件" if g["axis"] == "conditions" else "动作"
        passed = "是" if gid in preview["groups"] else "否"
        lines.append(f'| {members[0]["sample_id"]} | {label} · {meaning} | {desc} | {glue} | {passed} |')
    lines.extend(["", "## 尚未进入预览的动作", "",
                  "动作级证据未通过时暂缓，组内有成员未通过时也暂缓同组其余动作。", ""])
    for key, f in lookup.items():
        if key not in preview["action_nodes"]:
            why = "、".join(f["remaining"]) or "同组成员待核"
            lines.append(f'- {f["sample_id"]}　{f["action"]["focus"]["start"]}　{f["fact"]["focus"]}　{why}')
    lines.extend(["", "## 角色与时间的错例", "",
                  "列出两版得分有变化的时间和接收方。漏项与多项均按原文位置及所依附动作严格对齐。", ""])
    for x,y in zip(old,new,strict=True):
        for role in ("times", "recipients"):
            if x["scores"][role] == y["scores"][role]:
                continue
            for side, display in (("missed","漏项"), ("extra","多项")):
                for anchor, field, span in y["errors"]["relation"][side]:
                    if field == role:
                        lines.append(f'- {y["sample_id"]}　{role}　{display}　{anchor[1][2]} → {span[2]} [{span[0]},{span[1]})')
    SHEET.write_bytes(("\n".join(lines)+"\n").encode("utf8"))


def main():
    plan, labels = flash.prior.frozen()
    with closing(sqlite3.connect(run.DB.as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Ledger integrity check failed")
        records = asyncio.run(run.Session(db).panel(plan))
        usage = flash.summary(db)
    if not all(r["state"] == "success" and r["rounds"][-1]["items"] for r in records):
        raise ValueError("Incomplete panel, do not report scores")
    bundle = links.build(plan, records)
    preview = links.preview(plan, bundle)
    previous = read(flash.OUT / "Flash-关联结果.json")
    before, old = regression(labels, previous)
    if before["all"] != read(flash.OUT / "对照统计.json")["Flash"]["after"]["all"]:
        raise ValueError("Baseline changed")
    after, new = regression(labels, bundle)
    cover = Counter("selected" if isinstance(v, list) else v for rec in records
                    for v in rec["rounds"][-1]["coverage"].values())
    report = dict(before=before, after=after, position_only_before=positions(labels, old),
                  position_only_after=positions(labels, new), usage=usage, coverage=dict(cover),
                  groups=dict(Counter(g["logic"] for g in bundle["groups"].values())),
                  pending_nodes=len(preview["action_nodes"]), pending_groups=len(preview["groups"]),
                  withheld_roles=len(preview["withheld_roles"]), unmatched_priors=len(bundle["unmatched"]),
                  reference_sha256=flash.prior.LABEL_SHA, ledger_sha256=p.sha(run.DB.read_bytes()))
    for name, obj in (("抽取记录",records), ("关联结果",bundle), ("候选动作子图",preview),
                      ("评分差异",dict(before=old,after=new)), ("回归统计",report)):
        batch.write_json(OUT/(name+".json"), obj)
    write_sheet(old,new,records,bundle,preview)
    print("positions", report["position_only_before"], report["position_only_after"])
    print("coverage", cover, "groups", report["groups"], "preview", report["pending_nodes"])
    for k in ("action","actors","relation","complete","times","recipients"):
        print(k, before["all"]["scores"][k]["f1"], after["all"]["scores"][k]["f1"])


if __name__ == "__main__":
    main()
