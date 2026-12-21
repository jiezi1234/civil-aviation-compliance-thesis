"""Regenerate three SVG thesis figures from the frozen counts without contacting any service."""
from collections import Counter
import caac_general_diagnose as d
import caac_general_stress as stress
import caac_general_sample as samples
from caac_general_lock import ctx
from caac_foundation_figures import Figure, BLUE, GREEN, RUST, MUTED, GRAY, INK

LIGHT="#f2f6fa"
PALE="#e8f5f1"
WARM="#fff5ec"


def point(fig,x,y,fill,r=5,outline=None):
    edge=f' stroke="{outline}" stroke-width="2"' if outline else ""
    fig.lines.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}"{edge}/>')


def sampling():
    screen=ctx.read(samples.BLOCK)
    entries=ctx.read(samples.PANEL)["entries"]
    counts=Counter(screen["carriers"].values())
    received=len(screen["carriers"])-counts["未能获取合格原件"]
    family_count=screen["independent_clusters"]
    by=Counter((e["stratum"],e["channel"]) for e in entries)
    fig=Figure(41,"独立文件筛查与分层","从库外原件选取 30 个独立文件族",
               "先排除历史文件和相近版本，再按条文线索分配样本。每个文件族只取一条完整原文。")
    seq=[("取得原件",received,"份","另有 16 个入口未取到合格原件"),
         ("连续条文",screen["parsed"],"份",f'取得 {screen["articles"]:,} 段带下一条锚点的文本'),
         ("去重分组",family_count,"族",f'{screen["eligible_titles"]} 份通过旧库标题及文件检查'),
         ("首次验证",len(entries),"族",f'共 {sum(e["size"] for e in entries):,} 字正文，另验同文件上下文')]
    for i,(label,n,unit,note) in enumerate(seq):
        x=46+270*i
        fig.rect(x,148,246,142,PALE if i==3 else LIGHT,9)
        fig.text(x+14,181,label,18,GREEN if i==3 else BLUE,600)
        fig.text(x+14,228,f"{n} {unit}",32,INK,700)
        fig.text(x+14,265,note,14,MUTED)
        if i<3:
            fig.line(x+249,217,x+265,217,arr=True)
    fig.text(46,341,"六类预设线索",22,INK,600)
    for i,(s,color) in enumerate([("地区管理局",BLUE),("其他政府部门",GREEN)]):
        a=758+i*166
        fig.rect(a,325,17,16,color,3)
        fig.text(a+27,340,s,17,MUTED)
    for i,kind in enumerate(samples.FILTERS):
        x=48+(i%2)*548
        y=404+(i//2)*74
        fig.text(x,y,kind,19,INK,500)
        for j,(s,color) in enumerate([("地区管理局",BLUE),("其他政府部门",GREEN)]):
            n=by[kind,s]
            fig.rect(x+185+j*146,y-24,n*44,32,color,4)
            fig.text(x+185+j*146+n*22,y-2,str(n),17,"#fff",600,"middle")
        fig.text(x+485,y,"5 条",17,MUTED,400,"end")
    fig.footer("分层依据是抽样前可观察的文字线索。各层数量相同，不能据此推断整个民航语料库的分布。")
    return fig.path


def results():
    obj=ctx.read(d.study.REPORT)
    grades=obj["grades"]
    fig=Figure(42,"新文件抽取严格匹配","新文件首次验证中的严格匹配 F1",
               "同一组 30 份文件，137 个参考动作、363 条角色关系。圆点表示微平均 F1，横线表示按文件族重抽的 95% 区间。")
    x0=324
    def at(z):
        return x0+z*446
    for i in range(6):
        x=at(i/5)
        fig.line(x,173,x,588,GRAY,1)
        fig.text(x,159,f"{i*20}%",15,MUTED,400,"middle")
    fig.text(46,159,"检验内容",16,MUTED)
    fig.text(170,159,"阶段",16,MUTED)
    fig.text(883,159,"F1",16,MUTED,400,"end")
    fig.text(1101,159,"命中 / 多报 / 漏报",16,MUTED,400,"end")
    for i,(k,label) in enumerate([("action","动作"),("relation","角色关系"),("complete","完整匹配")]):
        y=204+145*i
        fig.text(46,y+38,label,21,INK,650)
        for j,(name,method,color) in enumerate([("主模型初读","whole",MUTED),("独立盲提","blind",BLUE),
                                               ("冻结程序","final",GREEN)]):
            q=y+38*j
            u=grades["totals"][method][k]
            ci=grades["uncertainty"]["percentile_95"][k]["f1"][method]
            fig.text(170,q+5,name,17,color,600 if j==2 else 400)
            fig.line(at(ci["low"]),q,at(ci["high"]),q,color,3)
            for p in ("low","high"):
                fig.line(at(ci[p]),q-5,at(ci[p]),q+5,color,1.5)
            point(fig,at(u["f1"]),q,color,6)
            fig.text(883,q+6,f'{u["f1"]:.2%}',18,color,650 if j==2 else 400,"end")
            fig.text(1101,q+6," / ".join(str(u[z]) for z in ("tp","fp","fn")),17,INK,400,"end")
        if i<2:
            fig.line(46,y+111,1104,y+111,GRAY,1)
    fig.footer("完整匹配要求动作和六类角色全部一致。另加情态后，命中从 24 个降到 17 个。区间只反映本组样本波动。")
    return fig.path


def contrast():
    data=ctx.read(stress.REPORT)["interventions"]
    fig=Figure(43,"历史与新文件分阶段对照","在哪一步拉开了完整匹配 F1 的差距",
               "复用已保存的两路回复，统一去掉历史候选和复核意见。两组用同一冻结程序回放。纵轴从零开始。")
    for i in range(6):
        y=533-71*i
        # At 1.5x, both endpoints fall on pixel boundaries across rasterizers.
        fig.line(116,y,1084,y,GRAY,1)
        fig.text(96,y+5,str(20*i)+"%",16,MUTED,400,"end")
    steps=[("主模型初读","whole"),("融合","merged"),("角色归类","typed"),("结构处理","structured"),("范围修订后","final")]
    for i,(name,_) in enumerate(steps):
        fig.text(166+209*i,580,name,18,INK,500,"middle")
    for pos,(key,label,color) in enumerate([("seen","开发文件 39 份",BLUE),("G","库外新文件 30 份",RUST)]):
        fig.line(148+pos*249,147,184+pos*249,147,color,3)
        point(fig,166+pos*249,147,color,5)
        fig.text(198+pos*249,153,label,17,color,600)
        values=data[key]["totals"]
        points=[(166+i*209,533-355*values[k]["complete"]["f1"],values[k]["complete"]["f1"]) for i,(_,k) in enumerate(steps)]
        for (a,b,_),(c,e,_) in zip(points,points[1:]):
            fig.line(a,b,c,e,color,3)
        for i,(x,y,v) in enumerate(points):
            point(fig,x,y,color,6)
            fig.text(x,y+(-17 if pos==0 else 29),f"{v:.2%}",18,color,650,"middle")
    fig.footer("两组文件的来源、难度和标注语境不同。此图展示回放差异，不能把差值全部归因于某一条规则。")
    return fig.path


def build():
    return [sampling(),results(),contrast()]


if __name__=="__main__":
    for f in build():
        print(f.name)
