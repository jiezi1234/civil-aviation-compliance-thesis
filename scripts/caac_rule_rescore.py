"""Post-exposure replay for both panels. Keep original results as separate experiments."""
from contextlib import closing
import json

import caac_rule_measures as ext
from caac_rule_followup import RESULT as PROBE, PANEL_SHA, LABEL_SHA
from caac_rule_challenge import DOC, EXTRA, EXTRA_REF, PANEL, REFERENCE, sg, ensure
from caac_rule_scan import ROOT, SAMPLE_SHA, ox, logic
from caac_rule_challenge_score import count, REF_SHA

PROBE_SHA="aaf7ce86861e2a37e08ef7e043ff56f47fccefc3f80ab22b7d05c94e0b8b00c6"
RESULT=ROOT/"扩展复算.json"
SHEET=DOC/"37-补充样本首测与修复.md"


def score():
    ensure(sg.file_sha(PROBE)==PROBE_SHA, "Probe drift")
    res={}
    for group,panel,reference,sha,label in (("S",PANEL,REFERENCE,SAMPLE_SHA,REF_SHA),("T",EXTRA,EXTRA_REF,PANEL_SHA,LABEL_SHA)):
        ensure(sg.file_sha(panel)==sha and sg.file_sha(reference)==label,"Different inputs")
        out={}
        with closing(sg.readonly()) as db:
            for x in json.loads(panel.read_bytes())["entries"]:
                row=sg.get_clause(db,x["unit_id"])
                ensure(all(row[k]==x[k] for k in ("body_sha256","file_sha256","doc_version_id","source_id")),"Changed source")
                text=row["body_text"]
                q,h=ext.discover(text)
                out[x["id"]]=dict(quantities=q,signals=logic.signals(text,list(ox.lists(text))),held=h)
        ref=json.loads(reference.read_bytes())["entries"]
        ensure(set(ref)==set(out),"Missing pair")
        table={k:count(ref[k],v) for k,v in out.items()}
        totals={k:sum(row[k] for row in table.values()) for k in next(iter(table.values()))}
        res[group]=dict(summary=totals,scores=table,observations=out)
    return dict(status="post_hoc_development",probe_sha256=PROBE_SHA,
                extension_sha256=sg.file_sha(sg.ROOT/"scripts"/"caac_rule_measures.py"),panels=res,issued=0)


def markdown(r):
    frozen=json.loads(PROBE.read_bytes())
    ref=json.loads(EXTRA_REF.read_bytes())["entries"]
    after=r["panels"]["T"]
    old,new=frozen["summary"],after["summary"]
    lines=["# 37　冻结后补充抽样与数值修复","",
           "[完整性验证](../37-业务规则完整性与发布验证.md)　·　[补充样本](./37-冻结后补充抽样.json)　·　"
           "[预标注](./37-补充样本复核基准.json)　·　[冻结程序首测](../../../../data/caac/rule-semantics-v1/冻结后补充核验.json)　·　"
           "[扩展后复算](../../../../data/caac/rule-semantics-v1/扩展复算.json)","",
           "先冻结逻辑和数值识别程序，再排除已用材料、21 个开发文件族和 120 个正式预留文件族。"
           "计划取 6 条数值、4 条时间、2 条并列，筛选后得到 6、3、1 条。短缺的两条未用重复来源填补。"
           "助手在读取程序输出前按原文选取 13 处数值和 4 处指定逻辑线索。没有第二人独立标注。","",
           f"首测完整命中 {old['hit']}/13，遗漏 {old['miss']}，另有 {old['extra']} 处未匹配输出。"
           f"扩展语法后在相同材料命中 {new['hit']}/13，遗漏 {new['miss']}，另有 {new['extra']} 处未匹配输出。"
           "数值要求原文片段、类别、比较方向、单位、数值、周期和起算信息一致。"
           "给出的次数、代词及共同条件是否适用于某个主体仍需核验。","",
           "| 样本与文件 | 指定数值表达 | 首测 → 修复 / 参考 | 作用范围 |",
           "| --- | --- | --- | --- |"]
    for k,entry in frozen["rows"].items():
        t=ref[k]
        first=entry["score"]["hit"]
        last=after["scores"][k]["hit"]
        quotes="、".join(x["text"] for x in t["quantities"]) or "仅查连接词"
        total=len(t["quantities"])
        display=f"{first} → {last} / {total}" if total else "未设数值目标"
        title=entry["doc"].replace("\n"," ").replace("|","｜")
        lines.append(f"| {k} {title} {entry['label']} | {quotes} | {display} | {t['note']} |")
    lines+=["","**判断边界**　T01 首测把同一频率拆为周期和单次上限，两条都不算完整。"
            "T02 的第二个数值只核对单位和原文，未推断它共享第一个比较词。T07 保留跨年月份和工作日序号，未计算法定日期。"
            "4 处指定线索均可检索，不能据此评价整条规则。后测已经使用这些原文调试，不能替代正式独立评测。"]
    return "\n".join(lines)+"\n"


if __name__=="__main__":
    result=score()
    sg.save(RESULT,result)
    SHEET.write_bytes(markdown(result).encode("utf8"))
    print({k:x["summary"] for k,x in result["panels"].items()})
