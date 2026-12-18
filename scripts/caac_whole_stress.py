"""Synthetic, non-statutory branch and refusal tests. Different wording from the 44 source items."""
from collections import Counter
import caac_whole_gate as gate
from caac_whole_tasks import sg, ensure, ROOT

REPORT = ROOT / "字段变形检查.json"


def challenges():
    roles = ["资料管理中心", "质量检查员", "值班负责人", "培训机构", "签约企业", "档案部门"]
    actions = ["移交", "签署", "归还", "补寄", "保留", "封存"]
    modals = [("必须","应"), ("禁止","禁"), ("可以","可"), ("应当","应"), ("不准","禁"), ("方可","可")]
    for i, (actor, h, (cue, m)) in enumerate(zip(roles, actions, modals, strict=True)):
        alternate = roles[(i+1)%len(roles)]
        n, k = 9+i, 24+i
        t = f"第九条　{actor}{cue}在{n}日内{h}记录表，{alternate}必须在{k}日内核对登记卡。"
        for field, val, expected in [
            ("actor", actor, "支持"), ("actor",alternate,"反驳"), ("actor",None,"缺项"),
            ("mode", m,"支持"), ("mode", "禁" if m!="禁" else "应","反驳"),
            ("quantity",f"{n}日内","支持"), ("quantity",f"{k}日内","反驳"),
            ("quantity",None,"缺项")]:
            yield "coexisting", t,h,field,val,True,expected
        t = f"凭证遗失时，由{actor}责令重新办理。"
        yield "by_agent",t,"责令","actor",actor,True,"支持"
        yield "by_agent",t,"责令","actor",alternate,True,"反驳"
        t = f"{actor}应当尽快核对台账。"
        yield "qualitative",t,"核对","quantity","15分钟",True,"无据"
        yield "qualitative",t,"核对","quantity",None,False,"可省"
        yield "qualitative",t,"核对","quantity",None,True,"待定"
        t = f"登记机构应当通知{actor}（已注销的除外）和{alternate}。"
        yield "exception", t,"通知","exception_target",actor,True,"支持"
        yield "exception", t,"通知","exception_target",alternate,True,"反驳"
        yield "exception", t,"通知","exception","已注销的除外",True,"支持"
        yield "exception", t,"通知","exception",None,True,"缺项"
    for cue, good, wrong in (("同时满足下列全部条件","且","或"), ("有以下情况之一","或","且"),
                             ("满足以下条件中的任一项","或","且"), ("同时具备以下条件","且","或")):
        t = "本次复验须"+cue+"：（一）样品合格；（二）封签完整。"
        yield "logic",t,"复验","join",good,True,"支持"
        yield "logic",t,"复验","join",wrong,True,"反驳"
    for t, h, f, candidate in [
        ("应当在3日内申请并在5日内办结。","办结","quantity","3日内"),
        ("工作组原则上宜尽快登记。","登记","mode","应"),
        ("资料管理中心和质量检查员均应当签字。","签字","actor","质量检查员"),
        ("详见附件一，收到后另行通知。","通知","actor","附件一"),
        ("提交后，可以要求当事人必须补正。","补正","mode","可"),
        ("同时或者分别满足有关条件的可以办理。","办理","join","且"),
    ]:
        yield "abstention",t,h,f,candidate,True,"待定"


def run():
    records, counts = [], Counter()
    for group, text, head, field, candidate, required, expected in challenges():
        ensure(text.count(head)==1,"Synthetic focus")
        i = text.index(head)
        vote = gate.audit_field(text, [i,i+len(head),head], field, candidate, required=required)
        hit = vote["result"]==expected
        counts[expected] += 1
        records.append(dict(group=group, text=text, required=required, expected=expected,
                            observed=vote, match=hit))
    return dict(type="synthetic_regression_only", expected=dict(counts), total=len(records),
                matched=sum(x["match"] for x in records),
                missed_bad=sum(x["expected"] in gate.rv.BAD and x["observed"]["result"] in gate.rv.GOOD
                               for x in records), records=records)


if __name__=="__main__":
    result = run()
    print({k:v for k,v in result.items() if k!="records"})
    print([(r["text"],r["expected"],r["observed"]["result"]) for r in result["records"] if not r["match"]][:8])
    sg.save(REPORT,result)
