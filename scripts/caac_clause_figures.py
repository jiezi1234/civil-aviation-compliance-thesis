"""Offline editable research diagrams. --write exports SVG. The default checks exact source bytes."""
from argparse import ArgumentParser
from caac_clause_tree import build
from caac_clause_study import file
from caac_whole_tasks import ctx, ensure
from caac_foundation_figures import Figure, INK, MUTED, GRAY, BLUE, GREEN, RUST

SKY, MINT, SAND = "#edf5fc", "#e6f6f1", "#fdf2e6"


def finish(fig, caption, save):
    fig.line(46,628,1104,628,GRAY,1)
    fig.text(46,664,caption,17,MUTED)
    data=("\n".join(fig.lines)+"\n</g>\n</svg>\n").encode("utf8")
    if save:
        fig.path.write_bytes(data)
    ensure(fig.path.read_bytes()==data, "Source changed "+fig.path.name)
    print(fig.path.name)


def workflow(save):
    t="设施损坏的，应当修复或者更换。"
    f=Figure(45,"片段与动作的双向核验","一项择一要求，两个可以回查的动作",
             f"自拟例句　「{t}」　位置从 0 开始，右端不计。")
    leaves=build(t)["leaves"]
    ensure(len(leaves)==2, "Example segmentation changed")
    f.text(46,164,"01　结构定位",21,BLUE,700)
    f.text(234,164,"条　›　段 1　›　分句 1",18,MUTED)
    f.text(1104,164,"两片相接，逐字还原目标原文",18,MUTED,400,"end")
    for z,x,w,desc in zip(leaves,[46,462],[392,642],["条件","行为与情态"]):
        a,b,q=z["span"]
        f.rect(x,188,w,108,SKY,9)
        f.text(x+22,224,f'片 {z["i"]}    [{a}, {b})',18,BLUE,600)
        f.text(x+w-21,224,desc,18,MUTED,500,"end")
        f.text(x+22,270,q,25,INK,700)
    f.line(242,296,242,343,arr=True)
    f.line(627,296,627,343,arr=True)
    f.line(956,296,956,343,arr=True)
    f.rect(46,351,392,111,MINT,8)
    f.text(68,388,"片 1　修饰两个候选动作",19,GREEN,600)
    f.text(68,432,"不把“损坏”列为一项义务",21,INK,600)
    for x,word,idx in [(462,"修复",1),(812,"更换",2)]:
        a=t.index(word)
        f.rect(x,351,292,111,MINT,8)
        f.text(x+22,388,f"A{idx}　→　片 2",18,GREEN,600)
        f.text(x+22,433,word,27,INK,700)
        f.text(x+270,432,f"[{a}, {a+len(word)})",19,MUTED,400,"end")
    f.text(783,416,"或",23,GREEN,700,"middle")
    f.text(46,518,"02　从原文查去向",20,BLUE,700)
    f.text(296,518,"每个片段都留下用途或疑点，检查是否遗漏分支、误把触发事实当作动作。",19,INK)
    f.line(46,547,1104,547,GRAY,1)
    f.text(46,591,"03　从动作查原文",20,GREEN,700)
    f.text(296,591,"核对每个核心、完整短语及选择关系。“或”不能被改成两项都要做。",19,INK)
    finish(f,"图中展示期望的结构。两个候选仍需核实主体、条件范围与原件版本，不能直接作为业务事实。",save)


def intervals(save):
    x=ctx.read(file("H","配对评估"))
    y=x["grades"]
    p=y["uncertainty"]["percentile_95"]
    f=Figure(46,"新文件首次对照与区间","新文件首次对照中，动作命中增加，完整匹配减少",
             "H 组　·　12 个新文件族各 1 条　·　40 个预标动作、113 条预标角色关系　·　只用冻结结果")
    def px(n):
        return 776+1040*n
    for cx,q in [(46,"F1 指标"),(213,"原版"),(320,"新版"),(440,"差值")]:
        f.text(cx,170,q,18,MUTED,600,"start" if cx==46 else "middle")
    f.text(806,170,"新版减原版的差值和 95% 配对区间",18,MUTED,600,"middle")
    for tick in [-.2,-.1,0,.1,.2,.3]:
        f.line(px(tick),199,px(tick),496,"#8193a6" if tick==0 else GRAY,2 if tick==0 else 1)
        f.text(px(tick),525,"0" if not tick else f"{tick:+.1f}",16,MUTED,400,"middle")
    for j,(k,label) in enumerate([("action","动作"),("relation","角色关系"),("complete","完整匹配")]):
        mid=246+110*j
        u,v=[y["totals"][t][k] for t in ["baseline","final"]]
        d=v["f1"]-u["f1"]
        ci=p[k]["final_minus"]["baseline"]
        a,b=ci["low"],ci["high"]
        color=GREEN if d>0 else RUST
        f.text(46,mid-3,label,22,INK,700)
        f.text(46,mid+27,f'命中 {u["tp"]} → {v["tp"]}',16,MUTED)
        for xx,vv in [(213,u),(320,v)]:
            f.text(xx,mid+7,f'{vv["f1"]:.3f}',24,INK,500,"middle")
        f.text(440,mid+7,f'{d:+.3f}',23,color,700,"middle")
        f.line(px(a),mid,px(b),mid,color,4)
        for n in (a,b):
            f.line(px(n),mid-7,px(n),mid+7,color,2)
        f.rect(px(d)-7,mid-7,14,14,color,7)
        f.text((px(a)+px(b))/2,mid-20,f"[{a:+.3f},  {b:+.3f}]",17,color,500,"middle")
    f.rect(46,553,1058,54,SKY,7)
    f.text(66,587,"三个区间都跨过零。样本较少，单个长清单就能明显改变动作 F1 的差值。",19,BLUE,600)
    finish(f,"按文件族配对重抽 5,000 次，取差值的分位数区间。完整匹配要求同一动作和六类角色完全一致，情态另计。",save)


def revision(save):
    first=ctx.read(file("H","配对评估"))
    replay=ctx.read(file("H","修正回放"))
    g=replay["deltas"]["action"]["counts"]
    f=Figure(47,"五条开发修正及剩余错误","看过结果再修正，只计为开发回放",
             "H 组　·　复用原始回复　·　5 条候选变化，另外 7 条保持原样　·　未覆盖首次成绩")
    for x,label in [(46,"条文"),(163,"修正内容"),(710,"动作命中"),(864,"多报"),(1018,"漏报")]:
        f.text(x,167,label,18,MUTED,600,"start" if x<500 else "middle")
    changes={"H02":"用所在短语区分重复的“报”","H03":"排除措施举例，复合动作仍有边界差异",
             "H08":"收窄方式的范围，找回提出、填写、注明","H10":"排除建议内容中的两个处置动作",
             "H11":"保留“建立健全”的完整谓词"}
    ensure(set(replay["changes"])==set(changes),"Unaccounted revision")
    for i,(sid,what) in enumerate([*changes.items(),("合计","全部 12 条，包括未变的 7 条")]):
        mid=212+i*60
        if sid=="合计":
            f.rect(46,mid-30,1058,58,SKY,8)
        elif i:
            f.line(46,mid-30,1104,mid-30,GRAY,1)
        f.text(59,mid+7,sid,20,BLUE,700)
        f.text(163,mid+7,what,19,INK,600 if i==5 else 400)
        for x,field in [(710,"tp"),(864,"fp"),(1018,"fn")]:
            def number(z):
                grades=z["grades"]
                stats=grades["totals"] if i==5 else grades["cases"][sid]
                return stats["final"]["action"][field]
            a,b=number(first),number(replay)
            f.text(x,mid+7,f"{a} → {b}",21,GREEN if a!=b else MUTED,600,"middle")
    f.text(46,589,f'找回 {g["recovered"]} 个旧漏报，移除 {g["removed_fp"]} 个旧多报，新增 {g["new_fp"]} 个多报。'
                  '“组织排除”与预标的“排除”位置不同。',19,RUST,600)
    finish(f,"变化按同一批样本逐条比较。动作定位更准确时，主体或条件依然可能错配。仍需用另一批新文件复验。",save)


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--write",action="store_true")
    args=parser.parse_args()
    for draw in (workflow,intervals,revision):
        draw(args.write)
