"""Public development questions, never counted as independent evaluation."""
AGENT_CASE = ("境内机场已确认外来物损伤航空器事件，符合报告标准，属于紧急事件，"
              "空管单位不是事发相关单位。谁上传签字确认表，报告表何时填报？")

QUESTIONS = {
    "agent": {"question":AGENT_CASE},
    "actor": {"question":"残损航空器搬移综合性演练由谁组织，至少多久组织一次？"},
    "logic": {"question":"托运行李因非旅客原因延误，旅客要求直接送达，承运人有哪些处理方式？"},
    "gap": {"question":"民用航空器事件调查中，事发相关单位无正当理由可以拒绝配合吗？请定位原文。"},
    "path": {"question":"请从《运输机场运行安全管理规定》第七十六条跨条追溯，外来物损伤航空器事件在符合报告标准且属于境内紧急事件时，关联的确认表报送条款与紧急报告时限条款在哪里？",
             "facts": {"confirmed":True,"reportable":True,"emergency":True,"domestic":True,"is_atc":False}},
    "outside":{"question":"如何在家制作南瓜面包？"},
}
