"""Reproducible editable illustrations for notes 38 to 40. No online dependencies."""
from caac_foundation_figures import Figure, BASE, BLUE, GREEN, RUST, GRAY, INK, MUTED
from caac_whole_archive import ctx, REPORT, firewall, ensure, ROOT
from caac_whole_graph import load, digest

PALE="#eef5fb"
WARM="#fdf3e9"
COOL="#e8f6f2"


def context(c, meta):
    t=c["source"]["span"][2]
    xs=c["cards"]
    who=[x["event"]["actors"] for x in xs]
    ensure(who==[[],[],[[51,55,"管制单位"]]] and t[50:51]=="。","Unexpected actor change")
    fig=Figure(38,"前句省略与后句明示","后一句的“管制单位”能补到前一句吗？",
               "Q18　·　《空中交通服务协调工作补充规范》第十条　·　下面保留底稿中的文字和句界。")
    for i,(title,text) in enumerate([("前句",t[3:51]),("后句",t[51:])]):
        y=144+i*62
        fig.rect(46,y,1058,53,PALE if not i else COOL,7)
        fig.text(63,y+34,title,17,BLUE if not i else GREEN,650)
        fig.text(129,y+34,text,18,INK)
    fig.text(46,306,"沿着原文顺序核对执行人",20,INK,650)
    fig.text(1104,305,"字符从 0 开始计数",16,MUTED,400,"end")
    for i,x in enumerate(xs):
        a=46+362*i
        f=x["event"]["focus"]
        color=GREEN if who[i] else RUST
        fig.rect(a,329,334,157,COOL if who[i] else WARM,8)
        fig.text(a+20,365,f'第 {i+1} 个动作　·　位置 {f[0]}',17,MUTED)
        fig.text(a+20,412,f[2],28,INK,700)
        fig.text(a+20,460,"候选主体　"+(who[i][0][2] if who[i] else "保留空位"),20,color,650)
    fig.line(756,320,756,498,BLUE,2)
    fig.text(46,542,"定义能解释简称",19,BLUE,650)
    fig.text(240,542,"第二条解释了“管制单位”的含义。它在后句中与“提交”直接相连。",19,INK)
    fig.text(46,588,"责任范围仍待核",19,RUST,650)
    fig.text(240,588,"前句给出了条件和动作。只凭相邻位置或简称定义，无法确定前句执行人。",19,INK)
    m=meta["actor_recovery"]
    fig.footer(f'开发组中，旧候选主体为空且能对齐的动作有 {m["total"]} 个。补后有 {m["counts"]["exact"]} 个与预标注一致、{m["counts"]["empty"]} 个留空、{m["counts"]["no_aligned_reference"]} 个谓词未对齐。')


def replay(meta):
    a=meta["grades"]
    fig=Figure(39,"严格命中与回放差异","首测结果和修复回放应当分开看",
               "每条横线的总长代表该组参考动作数。着色长度表示动作类型、原文位置和六类角色均匹配的比例。")
    for i,(name,k,base,label,stage) in enumerate([
        ("Q　开发组","q_replay","development","previous","旧候选"),
        ("V　短条文","v_replay","v_first","typed","隔离首测"),
        ("W　迁移组","w_replay","w_first","structured","迁移首测")]):
        y=190+i*132
        initial=a[base][label]["complete"]
        after=a[k]["totals"]["replay"]["complete"]
        n=initial["tp"]+initial["fn"]
        ensure(n==after["tp"]+after["fn"],"Different denominator")
        fig.text(46,y+10,name,20,INK,650)
        fig.text(46,y+40,f'{n} 个参考动作',16,MUTED)
        for j,(title,r,color) in enumerate([(stage,initial,BLUE),("修复回放",after,GREEN)]):
            b=y+45*j
            v=r["tp"]
            fig.text(244,b,title,18,color,600,"end")
            fig.rect(270,b-17,621,18,"#edf1f5",3)
            fig.rect(270,b-17,621*v/n,18,color,3)
            fig.text(982,b,f"{v} / {n}",20,INK,650,"end")
            fig.text(1102,b,f"{100*v/n:.1f}%",19,color,600,"end")
        if i<2:
            fig.line(46,y+74,1104,y+74,GRAY,1)
    fig.rect(46,541,1058,61,WARM,8)
    fig.text(65,579,"回放已使用这批样本发现的问题。估计新文件表现时，应保留两次首测各自的结果。",19,RUST,600)
    fig.footer("分母是预标注动作数，图中百分比为严格匹配召回率。额外动作另计，图中不评价完整逻辑、效力或法律结论。")


def review(meta):
    raw=ctx.read(firewall.REPORT)["results"]["contrasts"]
    examples=[x for x in raw["rows"] if x["after"]=="回查"]
    ensure([x["sid"] for x in examples]==["Q09","Q11","U02","U05"],"Changed contrastive gates")
    contrasts=ctx.read(ROOT/"正反单项题.json")
    labels=["执行机关","死亡例外限定谁","雷达连续工作上限","设施对应的人数"]
    proof=["核对“由民航地区管理局责令”","括号紧邻持有人，后面另列单位","题目问连续工作，原文另列值勤时长","原文同时写了旅客和机组"]
    fig=Figure(40,"正反题中的四次误放","四个错误说法如何被转入回查",
               "29 对单项题　·　以下各行来自故意构造的错误答案。对照题的机器判断只用于检查复核机制。")
    for x,h in zip([58,150,350,639,734],["样本","复核重点","送审的错误说法","初判","要求核对的证据"]):
        fig.text(x,166,h,18,MUTED,600)
    fig.line(46,185,1104,185,GRAY,1)
    for i,r in enumerate(examples):
        y=226+i*74
        s=r["sid"]
        err=contrasts[s][int(r["key"].split("/")[1])]["answer"].rstrip("。")
        for x,v,color in [(58,s,BLUE),(150,labels[i],INK),(350,err,RUST),(639,r["before"],RUST),(734,proof[i],INK)]:
            fig.text(x,y,v,17 if x==734 else 18,color,600 if x in (58,639) else 450)
        fig.line(46,y+28,1104,y+28,GRAY,1)
    z=meta["controls_after"]["contrasts"]
    a,b=z["before_inconclusive"],z["after_inconclusive"]
    fig.rect(46,504,1058,101,PALE,8)
    fig.text(65,543,f'错误说法被接受　{z["before_missed"]} → {z["after_missed"]}',20,BLUE,650)
    fig.text(423,543,f'未定或回查　{a} → {b}',20,BLUE,650)
    fig.text(782,543,f'识别出风险　{z["after_caught"]} / {z["risky"]}',20,BLUE,650)
    fig.text(65,582,"新增检查只撤回原有的接受意见。四题均转入回查，未增加自动判对数。",18,INK)
    fig.footer("上述检查是在分析本批失败后补入的。另一次复测中，Q21 有一条原本可接受的答案也被转入回查。")


def generate():
    BASE.mkdir(exist_ok=True,parents=True)
    data=load()
    meta=ctx.read(REPORT)
    ensure(meta["sealed_claims"]==digest(data),"Different trial")
    context(data["cases"]["Q18"],meta)
    replay(meta)
    review(meta)


if __name__=="__main__":
    generate()
