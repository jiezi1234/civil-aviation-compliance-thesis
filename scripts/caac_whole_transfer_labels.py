"""W pre-labels for a stringent scope-sensitive transfer check. Written before W inference."""
import re
import caac_whole_transfer as w
from caac_whole_transfer import ctx, sg, ensure
from caac_whole_validation_labels import rules, POLICY

STUDY = "af36050f42dd6b953c9557d6201065069fc8681e02fa51e81e65b1697bb5dd3f"
PACKETS = "247e85d908d54f160d953de43b21f3250c94cd3107cf30d441c1a21dcb250847"
NOTES = {
    "W01": "引号开头疑有残缺。跳过名称解释、引文及总括性权利描述。相似句按位置分开，不跨段借用后文发证机关。签注位置保留在动作原句。",
    "W02": "手册步骤承接不充分，只有E明确写出考试员。保留要求申请人填写的受托任务，后续步骤不强行补执行者。",
    "W03": "一个判定要求，民航空管单位是被判定对象，不当作判定人。三组用父级原文标条件，八个子例和阈值另看，未预设三组一律为或。",
    "W04": "当事人和管理机构区分。参加培训的资格限制单列条件。第二句按明示职责记录。",
    "W05": "两个技术要求，原文没有点名义务人。给系统提供部件不等于向人提交材料。防止结冰影响按目的保留。",
    "W06": "适用范围内的活动不是若干独立义务。多个并列角色共用遵守动作，规程属于依据。",
}
COMMON = ["对于持有飞行教员合格证的上述人员", "在本次换发执照中"]
A = "在新机长和副驾驶建立运行经历的运行中"
B = "在模拟机和飞机上的飞行训练中"
HOLDER = "这类执照的持有人"
GENERAL = "在其通过相应飞行教员执照理论考试和实践考试后"
PROBLEM = "如果申请人提交的文件里存在不能立即纠正的缺陷"


def teacher(i, condition):
    return [(s, i) for s in COMMON] + [condition]


def declare():
    # A selector is an exact literal, its ordinal, or (unique enclosing string, literal).
    instructor = "原飞行教员合格证持有人"
    return {
        "W01": [
            rules(("不能直接申请换发", "申请"), [instructor], d=[("申请换发飞行教员执照","飞行教员执照")],
                  x=["持有滑翔机类别等级教员合格证的人员除外"]),
            rules(("而应通过", "通过"), [instructor]),
            rules(("参加",1), [("执照的通用航空飞行教员","通用航空飞行教员")], c=["申请飞行教员执照的通用航空飞行教员"]),
            rules(("颁发飞行教员执照", "颁发", 1), d=[("颁发飞行教员执照", "飞行教员执照", 1)], c=[GENERAL]),
            rules(("参加",2), [("执照的运输航空飞行教员","运输航空飞行教员")],
                  c=["申请飞行教员执照的运输航空飞行教员"]),
            rules(("颁发飞行教员执照","颁发",2), d=[("颁发飞行教员执照","飞行教员执照",2)], c=["在通过相应考试后"]),
            rules("签注", [("局方在向这类人员","局方")], d=[("在其飞行教员执照上","飞行教员执照")],
                  c=["在向这类人员颁发飞行教员执照时"]),
            rules(("局方可颁发","颁发"), [("局方可颁发","局方")],
                  d=["带有“仅限于航线”限制的飞行教员执照"],
                  c=teacher(1,"在其完成运输航空飞行教员培训课程的理论培训后")),
            rules((A+"担任","担任",1), [(HOLDER,1)], c=[(A,1)]),
            rules((B+"担任","担任",1), [(HOLDER,1)], c=[(B,1)]),
            rules(("局方可为其颁发","颁发"), [("局方可为其颁发","局方")],
                  d=[("为其颁发飞行教员执照","飞行教员执照")],
                  c=teacher(2,"在其完成运输航空飞行教员培训课程的理论培训和模拟机培训后")),
            rules((A+"担任","担任",2), [(HOLDER,2)], c=[(A,2)]),
            rules((B+"担任","担任",2), [(HOLDER,2)], c=[(B,2)]),
        ],
        "W02": [
            rules("确保"), rules("填写", [("确保申请人","申请人")], d=["驾驶员执照和等级申请表"]),
            rules(("审查",1), ["考试员"], d=["不批准通知书","飞行经历记录本","训练记录"],
                  c=["对于考试失败后再次进行实践考试"]),
            rules(("审查",2), d=["航空器维修记录","航空器飞行记录本","适航证","航空器电台执照","航空器登记证"],
                  c=["如使用航空器进行实践考试"]),
            rules("确认", c=["如使用模拟设备进行实践考试"]),
            rules("退还", r=[("退还申请人","申请人")], d=["全部文件"], c=[PROBLEM]),
            rules("告知", r=[("告知申请人","申请人")], c=[PROBLEM]),
            rules("解释", r=[("向申请人解释","申请人")], c=[PROBLEM]),
            rules("安排", c=["如果需要"]),
        ],
        "W03": [rules("判定", c=["组织原因严重违规违章、超能力作业",
                                "关键设备设施状况严重不符合规章要求等不安全状态","关键岗位人员严重违章违规等不安全行为"])],
        "W04": [rules("参加", ["符合《无人驾驶航空器飞行管理暂行条例》中规定申请条件的人员"],
                     c=["符合《无人驾驶航空器飞行管理暂行条例》中规定申请条件"]),
                rules(("进行管理","管理"), ["各民航地区管理局","省级农业农村部门"])],
        "W05": [rules("提供"), rules("保证")],
        "W06": [rules("遵守", ["各级民用航空管理机构","空中交通管理机构","机场管理机构","管理者",
                              "航空器营运人","其他民用航空活动的单位","个人"])],
    }


def locate(t, spec):
    if isinstance(spec, str):
        key, word, n = spec, spec, None
    elif isinstance(spec[1], int):
        key, word, n = spec[0], spec[0], spec[1]
    else:
        key, word = spec[:2]
        n = spec[2] if len(spec) == 3 else None
    slots = list(re.finditer(re.escape(key), t))
    ensure((len(slots) == 1 if n is None else len(slots) >= n >= 1) and key.count(word) == 1,
           f"Bad anchor {key} count={len(slots)}")
    a = slots[(n or 1)-1].start() + key.index(word)
    return sg.span(t, a, a+len(word), word)


def build():
    ensure(sg.file_sha(w.STUDY)==STUDY and sg.file_sha(w.CONTEXT)==PACKETS, "Wrong program or evidence")
    cases = ctx.read(w.CONTEXT)
    result = []
    for sid, rows in declare().items():
        src = cases[sid]["T"]
        t = src["span"][2]
        refs = []
        for row in rows:
            refs.append(dict(kind="要求", **{k:locate(t,s) if k=="focus" else [locate(t,v) for v in s]
                                          for k,s in row.items()}))
        result.append(dict(sample_id=sid, unit_id=src["unit_id"], body_sha256=src["body_sha256"],
                           reference=refs, note=NOTES[sid]))
    return dict(samples=result, policy=POLICY, status="assistant_prelabel_before_inference", study=STUDY,
                packets=PACKETS)


if __name__=="__main__":
    sheet = build()
    ctx.freeze(w.LABELS, sheet)
    print(sg.file_sha(w.LABELS), sum(len(x["reference"]) for x in sheet["samples"]))
