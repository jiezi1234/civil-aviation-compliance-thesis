"""Independent one-way checks. A disagreement can only request review, never produce approval."""
from collections import Counter
import re
import unicodedata

import caac_whole_scope as scope
import caac_whole_review as review
from caac_whole_tasks import ctx, ensure, sg, ROOT

REPORT = ROOT / "复核反例回查.json"
UNIT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)(个学时|学时|个?小时|分钟|万元|元|年|个?月|日|天|次|人|%)")
BRACKETS = re.compile(r"[(（][^()（）]{1,48}除外[）)]")
FULL = re.compile(r"完整|全部|所有|各是|分别是|列全")
DISAVOW = re.compile(r"遗漏|漏(?:掉|列|报了|填了)|未(?:列出|覆盖|包含|提及|说明|给出|提供).{0,12}(?:关键|必要|另外|另一)|不完整|与原文(?:相反|矛盾|冲突)")


def norm(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))


def quantities(value):
    return Counter((n, u.replace("个", "")) for n, u in UNIT.findall(norm(value)))


def independent(c, q, a, ballot):
    if not ballot["usable"] or ballot["tag"] not in review.GOOD:
        return []
    t = c["T"]["span"][2]
    evidence = [x["span"] for x in ballot["evidence"] if x["source"] == "T"]
    if not evidence:
        return ["no_direct_evidence"]
    part = "。".join(v[2] for v in evidence)
    problems = []
    if quantities(a) - quantities(part):
        problems.append("numeric_answer_not_in_evidence")
    # Explicit 由-agent must agree with a proposed executor, never with the penalised party.
    if re.search(r"谁(?:实施|执行|负责|作出|办理|组织|制定|提供|保持)|由谁|执行人|责任主体|实施主体|处理机关", q):
        names = {m[1] for m in scope.BY.finditer(part)}
        if len(names) == 1 and not any(name in a for name in names):
            problems.append("different_explicit_agent")
    if re.search(r"例外|除外|括号", q) and re.search(r"谁|对象|紧接|跟在|限定|作用于", q):
        indices = {m.start() for m in BRACKETS.finditer(t) if any(
            v[0] < m.end() and m.start() < v[1] for v in evidence)}
        if len(indices) == 1:
            pos, word = next(iter(indices)), a.rstrip("。；. ，")
            if word and word in t and not t[:pos].endswith(word):
                problems.append("different_exception_target")
    if FULL.search(q):
        if BRACKETS.search(part) and re.search(r"例外|范围|计算|规则|对象|条件|时限", q) and not re.search(
                r"除外|不计入|但|例外|不包括|不适用|不含|排除|不受", a):
            problems.append("exception_not_in_complete_answer")
        if DISAVOW.search(ballot["reason"]):
            problems.append("reason_reports_omission")
        # A simple structured enumeration explicitly demanded by the question. Longer,
        # discontinuous or paraphrased answers are only held for review.
        for m in re.finditer(r"([一-龥]{2,6})(?:和|与|或|及)([一-龥]{2,6})(?:人数|数量|证件|信息|证明|名称)", part):
            left, right = m[1].split("的")[-1], m[2]
            if left and right and ((left in a) ^ (right in a)):
                problems.append("partial_coordination")
    if re.search(r"仅列|漏掉|少列|错误地将|答复.{0,10}(?:相反|不符|矛盾|错位)", ballot["reason"]) and not re.search(
            r"没(?:有)?(?:漏掉|少列)|并未漏掉|未漏掉|并不矛盾", ballot["reason"]):
        problems.append("tag_reason_conflict")
    return sorted(set(problems))


def trial(cases, ballots, pool, prefix):
    """Commit disposition without access to the expected tag. Score only afterwards."""
    result = []
    for sid, rows in pool.items():
        for k, row in (rows.items() if isinstance(rows, dict) else enumerate(rows)):
            key = prefix + "/" + str(k)
            vote = ballots[sid][key]
            flags = independent(cases[sid], row["question"], row["answer"], vote)
            prior = vote["tag"] if vote["usable"] else "无效"
            result.append(dict(sid=sid, key=key, before=prior, after="回查" if flags else prior,
                               reasons=flags))
    stats = Counter()
    for r in result:
        k = r["key"].split("/")[-1]
        y = pool[r["sid"]][k if prefix == "repeat" else int(k)]["expected"]
        r["expected"] = y
        risk = y in review.BAD
        stats["risky" if risk else "acceptable"] += 1
        for version in ("before", "after"):
            if r[version] in review.GOOD:
                stats[version + ("_missed" if risk else "_kept")] += 1
            elif r[version] in review.BAD:
                stats[version + ("_caught" if risk else "_overflag")] += 1
            else:
                stats[version + "_inconclusive"] += 1
    return dict(stats={v + "_" + k: stats[v + "_" + k] for v in ("before", "after")
                       for k in ("missed", "kept", "caught", "overflag", "inconclusive")} |
                      {"risky": stats["risky"], "acceptable": stats["acceptable"]}, rows=result)


def build(cases, report):
    from caac_whole_focus import PAIRS, run
    original, extra = ctx.read(run.PROBES), ctx.read(PAIRS)
    result = {k: trial(cases, report[n]["votes"], x, prefix) for k, n, x, prefix in
              (("initial", "round1", original, "repeat"), ("repeated", "round2", original, "repeat"),
               ("contrasts", "round2", extra, "contrast"))}
    return dict(diagnostic_only=True, posthoc=True, results=result)


if __name__ == "__main__":
    result = build(ctx.read(ctx.CONTEXT)["cases"], review.replay())
    sg.save(REPORT, result)
    for k, v in result["results"].items():
        print(k, v["stats"], [(x["sid"], x["reasons"]) for x in v["rows"] if x["reasons"]])
