"""Assistant-authored V reference. No model or old predictions are read here."""
from caac_whole_validation import ctx, sg, ensure, CONTEXT, STUDY, REFERENCE

STUDY_SHA = "836f8e4357998e013bda7d073fe11a1c4b0fd7063655e34b6ab91bc8db515915"
PACKETS = "e326cb3db3b0ec14d8f7d7a8c8c83b76b4b3cfed2d0259b95ac039348c5daece"
POLICY = [
    "只核所给文字。缺损文本不猜主体。可定位的业务谓词仍计入。",
    "主句和具有执行内容的受托子动作分别保留，职责、目的、定义、解释和方法不单独计作动作。",
    "清单或受检技术对象不是责任主体，明确的人和机构按本动作填报。相对方和协作对象单列。",
    "原文要求的报告、手册、文件、凭证入材料；方向、说明、系统、内容和被检查对象不自动算材料。",
    "并列共用的主体和时限可承接。后续分句另有前提时不借用未明确延续的接收人。",
    "标注为单一开发参考。分歧与可接受的不同分析保留，不是专业人员裁决。",
]
RISKS = {
    "V01": "安排工作与实际接收、处理区分。执行者换为专人，不把信息系统当主体。",
    "V02": "分类叙述与运输单位应做的动作分开。按技术细则是依据。",
    "V03": "说明性条文。标题、技术对象和检查目的均不能充当执行者。第4项描述用途。",
    "V04": "负责组织实施视作一个责任动作，机构名必须完整。",
    "V05": "制度描述与逐级报告分开。重大事项及时报告的接收方不另推断。",
    "V06": "首句可能跨条或残缺。保留省略许可及增加义务，不能把训练目的当成额外执行主体义务。",
    "V07": "仅监管要点标记前的规范性段落作为本次建图目标，解释可作为辅助线索。协调、开展和提出主语有分歧空间。",
    "V08": "地点和布局不能充当责任人。可选缓冲区取决于必要时。根据口岸实际情况能否跨逗号承接待核。",
    "V09": "前置括号及条号疑似残缺。保留能定位的审查动作，不补齐对象或主体。",
}


def rules(f, s=(), r=(), d=(), c=(), t=(), x=()):
    return dict(focus=f, actors=s, recipients=r, materials=d, conditions=c, times=t, exceptions=x)


FILES = ["《航空安全预警警示》", "《航空安全通告》"]
DOCS = {
    "V01": [
        rules("安排", ["民航企事业单位"]),
        rules("接收", ["专人"], d=FILES, t=["及时"]),
        rules("处理", ["专人"], d=FILES, t=["及时"]),
    ],
    "V02": [rules("确定", ["民航运输单位"])],
    "V03": [
        rules(("完全分解", "分解"), c=[("持久试验后的发动机", "持久试验后")]),
        rules("确认"),
        rules("确定"),
        rules("写入", d=["相应手册", ("手册或文件", "文件")]),
        rules(("应记录", "记录")),
        rules(("必须保持", "保持")),
    ],
    "V04": [rules("组织实施", ["中国民用航空局空中交通管理局"])],
    "V05": [
        rules(("行政检查情况报告地区管理局", "报告"), ["监管局"], [("报告地区管理局", "地区管理局")], t=[("监管局应当每月", "每月")]),
        rules(("本地区行政检查情况报告", "报告"), [("地区管理局应当每月", "地区管理局")],
              [("报告民航局空管行业管理部门", "民航局空管行业管理部门")], t=[("地区管理局应当每月", "每月")]),
        rules(("重大事项及时报告", "报告"), [("地区管理局应当每月", "地区管理局")],
              c=["重大事项"], t=[("重大事项及时报告", "及时")]),
        rules(("专项行政检查情况报", "报"), [("地区管理局应当按要求", "地区管理局")],
              [("情况报民航局空管行业管理部门", "民航局空管行业管理部门")], t=[("按要求及时", "及时")]),
    ],
    "V06": [
        rules("省略", c=["根据适用情况"]),
        rules("增加", ["合格证持有人"], c=["根据本单位具体情况"]),
    ],
    "V07": [
        rules("加强", [("机场管理机构应当加强", "机场管理机构")]),
        rules(("巡视，监控", "监控"), [("机场管理机构应当加强", "机场管理机构")]),
        rules("协调", [("机场管理机构应当加强", "机场管理机构")], c=["必要时"]),
        rules(("按照民航局相关规定开展安全评估", "开展"), ["有关部门"], c=["必要时"]),
        rules(("安全评估，提出解决方案", "提出"), c=["必要时"], d=[("安全评估，提出解决方案", "解决方案")]),
    ],
    "V08": [
        rules("划定", c=["根据口岸实际情况"]),
        rules("设置", c=["必要时"]),
        rules("符合"),
    ],
    "V09": [rules("审查")],
}


def locate(text, term):
    key, piece = term if isinstance(term, tuple) else (term, term)
    ensure(text.count(key) == 1 and key.count(piece) == 1, "Ambiguous label " + key)
    start = text.index(key) + key.index(piece)
    return sg.span(text, start, start + len(piece), piece)


def build():
    ensure(sg.file_sha(STUDY) == STUDY_SHA and sg.file_sha(CONTEXT) == PACKETS, "Validation inputs changed")
    cases = ctx.read(CONTEXT)
    ensure(set(DOCS) == set(RISKS) == set(cases), "Case coverage")
    labels = []
    for sid, rows in DOCS.items():
        src = cases[sid]["T"]
        text = src["span"][2]
        refs = []
        for rule in rows:
            refs.append(dict(kind="要求", **{k: locate(text, v) if k == "focus" else
                                           [locate(text, x) for x in v] for k, v in rule.items()}))
        labels.append(dict(sample_id=sid, unit_id=src["unit_id"], body_sha256=src["body_sha256"],
                           reference=refs, note=RISKS[sid]))
    return dict(samples=labels, policy=POLICY, status="assistant_prelabel_before_inference",
                study=STUDY_SHA, packets=PACKETS)


if __name__ == "__main__":
    result = build()
    ctx.freeze(REFERENCE, result)
    print(sg.file_sha(REFERENCE), sum(len(v["reference"]) for v in result["samples"]))
