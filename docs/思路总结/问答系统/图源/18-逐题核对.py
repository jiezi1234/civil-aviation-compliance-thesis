"""从脱敏记录生成三栏核对表。仅使用归档数据，保留失败轮次和原文。"""

from functools import cache
from html import escape
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / "附件/18-比较型问题"


@cache
def data(file):
    return json.loads((BASE / (file + ".json")).read_text("utf8"))


@cache
def runs(file):
    lines = (BASE / (file + ".jsonl")).read_text("utf8").splitlines()
    return {item["key"]: item["turns"] for item in map(json.loads, lines[1:-1])}


def cell(text):
    return escape(text, quote=False).replace("|", "&#124;").replace("\n", "<br>")


def source(uid):
    article = data("articles")[uid]
    pages = article["page_start"]
    hint = " · 原件第 " + str(pages) + " 页" if pages else " · 网页"
    return (
        cell("《" + article["title"] + "》" + article["label"] + hint)
        + "<br><br>"
        + cell(article["body_text"])
    )


def table(left, target, original):
    lines.extend(
        [
            "| 实际回答 | 参考要点 | 目标条文全文 |",
            "| --- | --- | --- |",
            "| " + left + " | " + target + " | " + original + " |",
            "",
        ]
    )


def answer(turn):
    hints = {
        "clarify": "需确认",
        "partial": "部分已查证",
        "empty": "证据不足",
        "source_only": "原文答复",
        "outside": "范围外",
        "unavailable": "服务异常",
    }
    return "**" + hints.get(turn["status"], turn["status"]) + "**<br>" + cell(turn["answer"])


def compare(case, run, title="", note="", follow=None):
    k = case["key"]
    sessions = runs(run)[k]
    result = data("items")[run][k]
    status = "通过" if result["passed"] else "未通过"
    if result["aligned"] is False and result["passed"]:
        status = "回答通过，分项引文未通过"
    summary = " · ".join([k, title, status] if title else [k, status])
    messages = follow or case["messages"]
    lines.extend(["### " + summary, "", "**提问**　" + cell(" → ".join(messages)), ""])
    if note:
        lines.extend([note, ""])
    if result["issues"]:
        lines.extend(["按登记要求核对，" + "、".join(result["issues"]) + "。", ""])
    expected = []
    if case["first"]:
        expected.append(
            dict(source="先返回原文", version="先问版本", compare="首轮也应覆盖两项")[case["first"]]
        )
    if case["notes"]:
        expected.append(case["notes"])
    expected.extend("／".join(item) for item in case["claims"])
    expected.extend("明确缺少依据 · " + g for g in case["gaps"])
    if not expected:
        expected.append("缺少直接依据，不得给出肯定结论。")
    left = "<br><br>".join(answer(t) for t in sessions)
    table(left, "<br><br>".join(map(cell, expected)), source(case["unit_id"]))


lines = [
    "# 比较型问答逐题核对",
    "",
    "先看尚需追问、评分分歧和修复前的错题。后面按批次列出所有登记问题。每题保留接口回答、预先登记的文字要点和目标条文全文。问答页的引文位置可在对应会话记录中核查。",
    "",
    "对照表来自开发库快照。参考要点用于评估问答程序，不作个案适用或现行效力判断。多版本题保留指定目标，未选择版本的轮次不能据此直接作答。",
    "",
    "[返回设计文档](../../18-比较型问题的语义拆分与多条件答案覆盖机制.md) · [逐题判定](items.json) · [合计](report.json) · [条文编号、链接和摘要](articles.json)",
    "",
    "## 先看首轮未答全的两题和一处分项评分差异",
    "",
]
cases = {
    name: {c["key"]: c for c in data(name)["cases"]} for name in ("cases", "transfer", "challenge", "free")
}

for case, comment in [
    ("F10", "同时读到两份材料，先让用户选文件。原题没有点名文件。"),
    ("F11", "目标条文已进入阅读范围。同名文件有两个版本，首轮询问版本。"),
]:
    c = cases["free"][case]
    compare(c, "active-free", "无文件名和条号 · 首轮", comment)
    follow = next(t["messages"] for t in data("follow")["tasks"] if t["key"] == case)
    compare(c, "active-follow", "另建会话再补充范围", "保留首轮判定，单独核对补充范围后的承接。", follow)
compare(
    cases["transfer"]["P19"],
    "final-probe",
    "共同前提",
    "“延误造成的损失”列在共同依据。一处原评分要求它和一般责任处在同一项内，严格分项检查保留未通过。",
)
lines.extend(["## 修复前的失败与专项压力题", ""])
for name, run, title in [
    ("cases", "before-focus", "旧程序"),
    ("transfer", "priorhold-probe", "旧程序迁移题"),
    ("transfer", "hold-probe", "第一次迁移验证"),
]:
    for key, v in data("items")[run].items():
        if not v["passed"] or v["aligned"] is False:
            compare(cases[name][key], run, title)
for code, why in [
    ("A17", "早期回答列出三档，未交代“上述”所指的前置范围。"),
    ("N06", "早期标签把“重新注册检查”缩成了“重新注册”。"),
]:
    compare(
        cases["challenge" if code == "N06" else "cases"][code],
        "extra-challenge" if code == "N06" else "shipping-focus",
        "额外阅读发现的问题",
        why,
    )
for c in data("stress")["cases"]:
    k = c["key"]
    lines.extend(["### " + k + " · 诊断性压力题", "", cell(c["messages"][0]), ""])
    current = runs("final-stress")[k][-1]
    original = "<br><br>".join(source(r["unit_id"]) for r in current["citations"])
    if k == "R05":
        lines.extend(
            [
                "早期两次模型格式异常，服务保留异常状态。重测通过。",
                "",
                cell(runs("release-stress")[k][-1]["answer"]),
                "",
            ]
        )
    check = "／".join(c["required"]) or "不应引用不相干的条文"
    if c["gap"]:
        check += "。单列缺证项“" + c["gap"] + "”"
    table(answer(current), cell(check), original or "此轮不应给出结论性引文。")

for name, file, title, caption in [
    ("cases", "active-focus", "66 组专项与对照题", "含两组先确认版本、两组对话承接和六组边界对照。"),
    ("transfer", "final-probe", "30 组迁移题复测", "首次结果另见上方。读过失败样本之后的复测仅作回归。"),
    (
        "challenge",
        "final-challenge",
        "18 组补测题复测",
        "首次运行是 extra-challenge。补充核对标签完整性后再跑，按复测列示。",
    ),
    (
        "free",
        "active-free",
        "12 组去掉文件定位信息的诊断题",
        "与迁移题、补测题共享目标条文，首轮按原来指定的条文严格判定。",
    ),
]:
    lines.extend(
        ["## " + title, "", caption + "[会话记录](" + file + ".jsonl) · [登记题目](" + name + ".json)", ""]
    )
    for case in cases[name].values():
        compare(case, file)

(BASE / "逐题核对.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf8", newline="\n")
