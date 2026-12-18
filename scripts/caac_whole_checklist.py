"""Independent of the reply store. Prepare textual checkpoints before reading either draft."""
from caac_whole_context import sg, ensure, read, CONTEXT, DOC, freeze

PATH = DOC / "39-新增五条原文核对表.json"
# actor phrases, predicate, key qualifier phrases. Questions concern the text only.
CASES = {
    "U01": [
        ("谁须填报必填项", ["事发相关单位"], "填报", 2, ["必填"]),
        ("选填项涉及时的要求", [], "填报", 3, ["若涉及", "必须"]),
    ],
    "U02": [
        ("一般连续值勤上限", ["管制员"], "超过", 1, ["连续值勤", "不得超过6 小时"]),
        ("雷达管制连续工作上限", ["管制员"], "超过", 2, ["直接从事雷达管制", "不得超过2 小时"]),
        ("雷达管制两次工作间隔下限", ["管制员"], "少于", 1,
         ["直接从事雷达管制", "两次工作", "不得少于30 分钟"]),
    ],
    "U03": [
        ("代管时谁制定计划、到何时", ["提供服务的管制单位"], "制定", 1, ["代为提供时", "直至代管终止"]),
        ("代管时谁实施计划、到何时", ["提供服务的管制单位"], "实施", 1, ["代为提供时", "直至代管终止"]),
    ],
    "U04": [
        ("按本单位标准发放", ["参建单位"], "发放", 1, ["本单位制定的配备标准", "劳动防护用品"]),
        ("发放并做好登记", ["参建单位"], "登记", 1, ["附件２"]),
    ],
    "U05": [
        ("需具备撤离设施，不推定具体责任人", [], "具备", 1, ["迅速撤离飞机", "设施"]),
        ("设施对应人数", ["设施"], "相对应", 1, ["旅客和机组人数"]),
        ("布局、出口与撤离要求", ["座舱内部布局", "紧急出口的位置和数量"], "便于", 1, ["迅速撤离飞机"]),
    ],
}
RISKS = {
    "U01": "选填不等于可任意省略，第二句的主体如承接须说明依据。",
    "U02": "题名为参考学习资料，三项上限和下限须分别归属。不能据此判断法规效力。",
    "U03": "制定与实施共用代管条件和终止限定。",
    "U04": "登记不能丢失，附件２为引用线索，不能凭空展开附件内容。",
    "U05": "条名与正文、英文字形和条号存在异常。不猜测哪个机构承担义务，原页另核。",
}


def source_sheet():
    cases = read(CONTEXT)["cases"]
    entries = []
    for sid, checks in CASES.items():
        t = cases[sid]["T"]["span"][2]
        for prompt, subjects, focus, n, qualifiers in checks:
            start = -1
            for _ in range(n):
                start = t.find(focus, start + 1)
                ensure(start >= 0, "Occurrence: " + sid + " " + focus)
            ensure(all(x in t for x in subjects + qualifiers), "Unanchored checkpoint " + sid)
            entries.append(dict(sid=sid, question=prompt, actor_contains=subjects, requires=qualifiers,
                                focus=sg.span(t, start, start + len(focus), focus)))
    return dict(context_sha=sg.file_sha(CONTEXT), entries=entries, warnings=RISKS,
                origin="assistant_from_text_before_reading_replies", purpose="development_checkpoints_only")


if __name__ == "__main__":
    sheet = source_sheet()
    freeze(PATH, sheet)
    print(sg.file_sha(PATH), len(sheet["entries"]))
