"""Editable project figures. Labels are derived from the frozen development runs."""
from caac_foundation_figures import Figure,BLUE,GREEN,RUST,GRAY,INK,MUTED
from caac_rule_graph import read,ensure,GRAPH
from caac_rule_eval import RESULT
from caac_rule_followup import RESULT as PROBE
from caac_rule_challenge_score import RESULT as FIRST
from caac_rule_rescore import RESULT as REPLAY


def exception(g,r):
    x,=g["exceptions"].values()
    groups=[g["groups"][i] for i in g["rules"][x["owner"]]["groups"]]
    ensure(len(groups)==1 and groups[0]["expr"]["op"]=="any","Changed example")
    fig=Figure(35,"告知对象与局部例外","“除外”影响哪一位告知对象",
               "Q11　·　只检查一个告知分支。假设外层触发条件已成立，分别改变括号中的事实。")
    fig.rect(46,144,1058,102,"#eef5fb",10)
    fig.text(67,180,"原文片段",17,BLUE,600)
    target,peer=x["target"]["span"][2],x["peer"]["span"][2]
    fig.text(67,220,"告知"+target+x["scope"][2]+"和"+peer,24,INK,600)
    headers=["已确认的事实",target,peer]
    for i,row in enumerate(headers):
        fig.text([68,448,814][i],300,row,21,BLUE,650)
    fig.line(46,319,1104,319,GRAY,1)
    states=[True,False,None]
    for i,excluded in enumerate(states):
        z,=[d for d in r["local"][x["id"]] if d["trigger"] is True and d["excluded"] is excluded]
        y=363+79*i
        fig.text(68,y,["持有人已经死亡","持有人未死亡","持有人情况未知"][i],20,INK,550)
        for col,field in ((448,"target"),(814,"peer")):
            state=z[field]
            color=GREEN if state is True else RUST if state is False else MUTED
            fig.text(col,y,"保留在范围内" if state is True else "从该分支排除" if state is False else "信息不足",20,color,650)
        fig.line(46,y+28,1104,y+28,GRAY,1)
    fig.text(68,597,"括号与持有人紧邻，后面另列所在单位。原文未将这个例外附到收回证件和办理注销两个动作上。",18,MUTED)
    fig.footer("推演仅供核对作用范围。原文版本、触发事实和完整业务含义仍待复核。")


def quantity(g,r):
    obs,=[q for q in g["quantities"].values() if q["span"][2]=="不少于60小时"]
    tests=r["numeric"][obs["id"]]["trials"]
    fig=Figure(36,"下限与时限分开核对","实习飞行时长与完成期限分开核对",
               "Q20　·　“实习飞行不少于60小时”和“自获得执照之日起180日内完成”限制不同的量。")
    fig.text(46,166,"累计时长",21,BLUE,650)
    fig.text(220,166,"比较原文中的完整下限。小时数等于 60 时，满足这一项。",18,MUTED)
    for i,t in enumerate(tests):
        x=46+i*363
        bg,c=("#e8f6f2",GREEN) if t["met"] else ("#fdf3e9",RUST)
        fig.rect(x,190,332,126,bg,9)
        fig.text(x+20,242,t["value"]+" "+t["unit"],29,c,700)
        fig.text(x+20,285,["小于 60，未达到","等于 60，达到","大于 60，达到"][i],19,INK,500)
    fig.text(47,357,"60 学时与 60 小时的单位不同。没有换算依据时停止比较。",18,MUTED)
    fig.line(46,386,1104,386,GRAY,1)
    fig.text(46,432,"完成期限",21,BLUE,650)
    fig.text(220,432,"起点和计时口径均已核实时，才能对照经过的日数。",18,MUTED)
    fig.line(94,494,1032,494,BLUE,3,True)
    for x in (99,964):
        fig.rect(x,481,4,27,BLUE)
    fig.text(50,542,"获得执照之日",19,INK,600)
    fig.text(1050,542,"180 日边界",19,INK,600,"end")
    fig.text(540,477,"原文给出 180 日内",19,BLUE,600,"middle")
    fig.text(46,595,"即使累计时长达到要求，也不能据此断言在期限内完成。",18,MUTED)
    fig.footer("这里只比较数值与原文字段，未计算具体日期，未判定个案是否适用。")


def evaluation(r):
    groups=read(REPLAY)["panels"]
    data=[("开发样本 S",21,read(FIRST)["summary"]["first"],groups["S"]["summary"]),
          ("补充样本 T",10,read(PROBE)["summary"],groups["T"]["summary"])]
    fig=Figure(37,"首次识别与修复复算","两批文件的数值表达核对",
               "完整匹配要求片段、类别、数值、单位、方向、周期与起算信息一致。每行只比较同一批原文。")
    for i,(label,size,x,y) in enumerate(data):
        top=164+i*197
        fig.text(46,top,label,21,INK,650)
        count=x["hit"]+x["miss"]
        fig.text(251,top,f"{size} 个文件族　·　{count} 处数值参考",18,MUTED)
        for j,record in enumerate((x,y)):
            t=top+28+j*50
            fig.text(47,t+20,["首次识别","同样本复算"][j],18,MUTED)
            fig.rect(200,t,617,25,"#e8eef3",4)
            fig.rect(200,t,round(617*record["hit"]/count),25,[BLUE,GREEN][j],4)
            fig.text(840,t+20,f"{record['hit']} / {count}",19,INK,650)
            fig.text(1104,t+20,f"另有 {record['extra']} 处未匹配输出",16,MUTED,400,"end")
    fig.line(46,521,1104,521,GRAY,1)
    fig.text(47,564,"S 组用于开发，T 组在首版规则冻结后取样。看到 T 组的漏点后又扩展了写法。",18,INK,500)
    fig.text(47,599,"两组复算都使用了调试过的原文，不能据此预测新文件上的准确率。",18,RUST,600)
    fig.footer(f"在另一组 Q 开发材料上，{r['summary']['protected']['checks']} 次受保护查询只返回原文，未发布业务断言。")


if __name__=="__main__":
    data,report=read(GRAPH),read(RESULT)
    exception(data,report)
    quantity(data,report)
    evaluation(report)
