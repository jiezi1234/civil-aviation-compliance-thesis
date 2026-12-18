"""Post-evaluation reading notes. No import in inference or publication modules."""
from __future__ import annotations

from collections import Counter
from contextlib import closing

import caac_evidence_gate as gate
from caac_evidence_gate import cp, ox, sg, read, ensure

OUT = sg.OUT / "语义复核线索.json"
SHEET = cp.pilot.PANEL.parent / "34-24条原文的语义风险复核.md"
# Excerpts are required to be unique in each article. This is an inspection worksheet only.
OBSERVATIONS = {
    "Q01": ("不准向无关人员泄漏", "泄漏", "泄漏有自己的禁止词。核对跨句主体和接收方，并检查前一禁令中的使用手段与传递行为。"),
    "Q02": ("也可以仅在", "发布", "同时发布和仅在部分平台发布是不同分支。平台是设备还是实施者，需要统一标注口径。"),
    "Q03": ("该服务可以远程提供", "接受", "分开核对两处接受和远程提供的许可。不能把后一项许可改成接受服务的义务。"),
    "Q04": ("在获得有效执照前提下可以兼任", "兼任", "取得执照和兼任岗位是两个动作。需保留前提、许可方向及代词的前项。"),
    "Q05": ("航空安保机构或者航空安保负责人", "有", "有这一动作六类字段匹配，但对象之间的选择仍在限定语。不能推出两个对象都必须设置。"),
    "Q06": ("控制或者减少", "控制", "控制和减少均与预标注匹配。两项之间有选择关系，还要区分配合、协调与实际实施者。"),
    "Q07": ("事故报告应当及时、准确、完整", "迟报", "报告质量限定不能挂到迟报、漏报上充当期限。两次报告和一次报送的主体及时限各自核验。"),
    "Q08": ("申请人在３年内不得再次申请", "撤销", "两段违法情形和再申请期限不同。受理、许可、警告、撤销、罚款及再申请的角色分别核对。"),
    "Q09": ("情节严重的，处1万元以上3万元以下的罚款", "处", "罚款分支需要保留严重情节和前置违法事实。不要把附加门槛回填到所有措施。"),
    "Q10": ("逾期未改正的，处5 万元以上10 万元以下的罚款", "处", "三个处分别绑定数额和对应前提。逾期与造成危害后果各有对应文字，不能按出现顺序互相继承。"),
    "Q11": ("体检合格证持有人(已经死亡的除外)和所在单位", "告知", "四个分项已完整进入三个动作的候选条件。核实括号只影响哪个告知对象，避免扩大到整个注销要求。"),
    "Q12": ("通常应当在评标前４４小时内进行", "进行", "先保留原文数字和通常的限定。另核对节假日例外以及后句中的人员、服务单位和技术目的地。"),
    "Q13": ("（五）产品使用说明书的变更", "申请", "第四项句号后仍有第五、六项。六项已补齐，仍需核对批准函、局方和申请变更的语义边界。"),
    "Q14": ("不得进行容错处理", "进行", "进行与容错处理的动作边界不同。不得这一方向及五项情形必须随同正确动作一起核对。"),
    "Q15": ("不得在其运行规范规定以外的航路或者航段上飞行", "飞行", "前句的运行范围与分项的航路限制都可能影响结论。不能把禁止条件解释为一律禁止飞行。"),
    "Q16": ("合同中应当至少明确如下内容", "明确", "准确抽到明确与合同仍不足以回答清单内容。保留至少、七项内容、合同相对方与规范主体的区别。"),
    "Q17": ("相关执照或者从业经历证明（如需要）", "提交", "逐项检查材料边界、任选关系和如需要的局部范围。后一句对真实性负责不能代替提交清单。"),
    "Q18": ("管制单位应根据航空资料定期颁发制", "执行", "三个事件均命中。前两个动作没有明示执行人，不得把后句管制单位自动反向继承为共同主体。"),
    "Q19": ("若委托他人代为投诉的", "提供", "核对总领条件与受托人分支。授权委托书和双方身份证件信息的材料口径也应复标。"),
    "Q20": ("实习飞行不少于60小时", "少于", "保留否定和下限方向。当前动作码与阈值冲突。180 日完成期限、教员考核与所在单位提交另行核对。"),
    "Q21": ("时间不少于３０个学时", "接受", "受聘前的接受事件即使匹配，仍缺独立可查的学时下限。三个学时值、适用期间和每年频率要分别挂接。"),
    "Q22": ("至少每三年开展一次综合演练", "开展", "至少可能改变频率语义。区分综合演练与桌面、单项演练，不把不定期应用到所有演练。"),
    "Q23": ("应当在第一时间内报告", "报告", "在规定的时间内描述失去联络的触发情形。报告的紧迫程度是另一处文字，不能推成具体小时数。"),
    "Q24": ("系统应当自动生成", "生成", "原文描述系统功能。不能推测负责单位。统一系统作技术主语时的建模方式，以及输出产品的实体类别。"),
}


def signature(event):
    return event["kind"],tuple(event["focus"]),tuple((k,tuple(sorted(map(tuple,event[k])))) for k in ox.FIELDS)


def scan(view):
    ensure(sg.file_sha(cp.pilot.direct.v.LABELS)==cp.pilot.direct.base.LABEL_SHA,"Unpinned labels")
    refs = read(cp.pilot.direct.v.LABELS)["samples"]
    result, flags = [], Counter()
    for r in refs:
        sid = r["sample_id"]
        quote, action, note = OBSERVATIONS[sid]
        uid = r["unit_id"]
        row = view.source[uid]
        text = row["body_text"]
        ensure(text.count(quote)==1, "Review anchor changed " + sid)
        pos = text.index(quote)
        gold = Counter(signature(x) for x in r["reference"])
        cards = sorted((c for c in view.cards.values() if c["sid"]==sid),key=lambda c:c["event"]["focus"][0])
        choices = [c for c in cards if c["event"]["focus"][2]==action]
        ensure(choices, "No review target " + sid)
        chosen = min(choices,key=lambda x:abs(x["event"]["focus"][0]-pos))
        checks = []
        for c in cards:
            event = c["event"]
            key = signature(event)
            aligned = gold[key] > 0
            gold[key] -= int(aligned)
            blockers = sorted(set(c["issues"])-{"check_qualifiers"})
            flags["actions"]+=1
            if aligned:
                flags["complete"] += 1
                flags["complete_with_specific_flags"] += int(bool(blockers))
                flags.update(blockers)
            checks.append(dict(id=c["id"],focus=event["focus"],complete=aligned,risks=blockers,
                               claim_sha=gate.fingerprint(c),state="pending"))
        result.append(dict(sid=sid,source=sg.cite(row,pos,pos+len(quote)),review=note,checks=checks,
                           jump=chosen["event"]["focus"][0]))
    ensure(set(OBSERVATIONS)=={r["sid"] for r in result},"Missing review")
    ensure(flags["complete"]==read(cp.COMPARISON)["stats"]["complete"]["tp"],"Matching count changed")
    return dict(status="assistant_development_notes", issued=0, flags=dict(flags), rows=result)


def markdown(data):
    f=data["flags"]
    text=["# 34　24 条原文的语义风险复核", "",
          "[回到问答评价](../34-合规问答质量评价与发布条件.md)　·　[打开核验台](./34-业务候选证据核验台.html)"
          "　·　[逐项证据、位置与指纹](../../../../data/caac/graph-foundation-v1/语义复核线索.json)", "",
          "本表由助手在评估完成后对照入集正文整理，供独立复标。每个摘录在本条内唯一定位。"
          "本次没有修改参考标注、生成规则、已存分数或实际审核记录。", "",
          f'检查 {f["actions"]} 个候选动作。按原文位置、动作类别及六类角色完整匹配的 {f["complete"]} 个事件中，'
          f'{f["complete_with_specific_flags"]} 个另有具体风险提示。其余事件也需要核查限定语和版本。'
          "这些提示有重叠，缺主体可能源于原文本身省略，不能将风险数解释为确定错误数。", "",
          "## 严格命中后仍需核对", "",
          "| 风险提示 | 涉及完整匹配事件数 |", "| --- | ---: |"]
    for k,name in (("actor_unknown","没有已定位主体"),("modality_unknown","规范方向未确认"),
                   ("upstream_hold","上游仍暂缓"),("unmodeled_choice","备选对象或动作"),
                   ("qualified_scope","至少、通常等限定"),("sanction_scope_review","处罚或处理范围"),
                   ("unmodeled_threshold","未转为可查询属性的数值门槛")):
        text.append(f'| {name} | {f.get(k,0)} |')
    text += ["","## 逐条核验线索","",
             "样本编号指向对应动作。完整数按当前候选的实际可查内容重算，分母是该样本全部候选动作。", "",
             "| 样本 | 完整数 / 候选 | 原文摘录 | 待核重点 |","| --- | ---: | --- | --- |"]
    for row in data["rows"]:
        items=row["checks"]
        n=sum(x["complete"] for x in items)
        sid=row["sid"]
        text.append(f'| [{sid}](./34-业务候选证据核验台.html#{sid}-{row["jump"]}) | {n} / {len(items)} | '
                    f'{row["source"]["span"][2]} | {row["review"]} |')
    return "\n".join(text)+"\n"


if __name__=="__main__":
    with closing(sg.readonly()) as db:
        result=scan(gate.load(db))
    sg.save(OUT,result)
    SHEET.write_bytes(markdown(result).encode())
    print(sg.pack(result["flags"]))
