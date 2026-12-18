"""Editable SVG figures for the three foundation notes. No browser or network calls."""
from html import escape
import json

from caac_source_graph import OUT, ROOT

BASE = ROOT / "docs/思路总结/知识图谱/图源"
INK, MUTED, BLUE, GREEN, RUST, GRAY = "#152e46","#485f74","#26639a","#087767","#ad481d","#dbe4ec"


def read(name):
    return json.loads((OUT / (name + ".json")).read_bytes())


class Figure:
    def __init__(self, idx, name, title, subtitle):
        self.path = BASE / f"{idx}-01-{name}.svg"
        self.lines = [
            '<svg xmlns="http://www.w3.org/2000/svg" width="1150" height="694" viewBox="0 0 1150 694">',
            f"<title>{escape(title)}</title><desc>{escape(subtitle)}</desc>",
            '<defs><marker id="arr" orient="auto" markerWidth="12" markerHeight="12" refX="8" refY="6" '
            'markerUnits="userSpaceOnUse"><path d="M2,1 L8,6 L2,11" stroke="#698398" stroke-width="2" '
            'stroke-linejoin="round" fill="none"/></marker></defs>',
            '<rect width="1150" height="694" fill="#fff"/>',
            '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" font-variant-numeric="tabular-nums">'
        ]
        self.text(45,59,title,31,INK,700)
        self.text(1104,54,f"图 {idx}-1",18,MUTED,500,"end")
        self.text(46,96,subtitle,18,MUTED)
        self.line(46,119,1104,119,GRAY,1)

    def text(self,x,y,s,size=18,c=INK,w=400,align="start"):
        self.lines.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{c}" font-weight="{w}" '
                          f'text-anchor="{align}">{escape(str(s))}</text>')

    def rect(self,x,y,w,h,fill,r=0):
        self.lines.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}"/>')

    def line(self,a,b,c,d,color="#698398",w=2,arr=False):
        head = ' marker-end="url(#arr)"' if arr else ''
        self.lines.append(f'<line x1="{a}" x2="{c}" y1="{b}" y2="{d}" stroke="{color}" stroke-width="{w}"{head}/>')

    def footer(self,txt):
        self.line(46,628,1104,628,GRAY,1)
        self.text(46,664,txt,17,MUTED)
        self.path.write_bytes(("\n".join(self.lines)+"\n</g>\n</svg>\n").encode())


def layers():
    src = read("来源图核验")
    counts = src["counts"]
    work = read("业务核验工作单")
    fig = Figure(32,"来源图与业务发布边界","原文可以回查，业务判断另行审核",
                 "条文集 v1　·　结构连接只确认数据来自哪里。业务主张与核验记录分别保存。")
    fig.text(47,162,"全库来源",21,BLUE,700)
    stages = [("发布记录",counts["publication"],"保留发布页"),
              ("文件载体",counts["carrier"],"逐份核对文件哈希"),
              ("条文版本",counts["clause"],"保留版本与条号"),
              ("证据片段",counts["piece"],"上下文与证据分开")]
    for i,(label,n,caption) in enumerate(stages):
        x = 47 + i*274
        fig.rect(x,186,234,142,"#eef5fb",9)
        fig.text(x+18,220,label,19,INK,600)
        fig.text(x+18,268,f"{n:,}",34,BLUE,700)
        fig.text(x+18,303,caption,17,MUTED)
        if i<3:
            fig.line(x+242,258,x+267,258,arr=True)
    fig.text(47,368,f'标题和条号同时相同的 {src["ambiguous_title_label"]} 组记录保留全部候选。目录状态不能单独确定适用日期。',18,MUTED)
    fig.line(46,396,1104,396,GRAY,1)
    fig.text(47,435,"业务核验",21,GREEN,700)
    fig.text(187,435,"第四轮开发样本　·　与全库来源分开计数",17,MUTED)
    stages = [("候选动作",f'{work["candidate_count"]} 个待核',"主体、时限、例外逐项留证",BLUE,"#eef5fb"),
              ("核验条件","按主张和版本确认","缺字段、冲突或证据失效时暂缓",RUST,"#fdf3e9"),
              ("正式问答",f'{work["human_reviewed"]} 个获准使用',"当前仅给出原文和待核提示",GREEN,"#e8f6f2")]
    for i,(label,val,note,accent,bg) in enumerate(stages):
        x=47+366*i
        fig.rect(x,457,324,141,bg,9)
        fig.text(x+17,490,label,18,accent,600)
        fig.text(x+17,535,val,24,INK,700)
        fig.text(x+17,573,note,17,MUTED)
        if i<2:
            fig.line(x+332,527,x+358,527,arr=True)
    fig.footer("文件载体与法定版本分开管理。一次核验只覆盖该条主张、对应字段、证据和适用范围。")


def extraction():
    r = read("开放抽取回放")
    a = read("重新关联核验")
    b = read("条件补充对照")
    fig = Figure(33,"开放抽取覆盖与误报","模型能选到的关系，和实际选对的关系",
                 "第四轮开发样本　·　24 份文件　·　87 个参考动作　·　228 条参考角色关系")
    fig.text(46,161,"请求里两端都可选的参考关系",21,INK,700)
    fig.text(1102,161,"分母为 228 条参考关系",17,MUTED,400,"end")
    for i,(k,name) in enumerate([("legacy","旧清单"),("expanded_actions","扩展动作后"),
                                 ("with_lists","再保留完整分项"),("open","全部片段建议")]):
        n = r["counts"][k]["both"]
        y = 201+i*40
        fig.text(46,y,name,18)
        fig.rect(245,y-16,649,17,"#edf1f5")
        fig.rect(245,y-16,round(n/228*649,2),17,BLUE if i<3 else GREEN)
        fig.text(952,y,n,19,INK,600,"end")
        fig.text(1104,y,f"{n/228:.1%}",18,MUTED,500,"end")
    fig.line(46,351,1104,351,GRAY,1)
    fig.text(46,393,"实际关系预测",21,INK,700)
    for x,name,col in [(554,"命中",GREEN),(684,"多报",RUST)]:
        fig.rect(x,379,15,15,col,2)
        fig.text(x+23,393,name,17,MUTED)
    fig.text(1104,393,"角色关系 F1",17,MUTED,400,"end")
    for i,(label,rec) in enumerate([("旧混合方案",a["stats"]["legacy"]),("分型重判",a["stats"]["typed"]),
                                    ("仅补充完整条件组",b["stats"])]):
        y = 454+61*i
        m = rec["relation"]
        fig.text(46,y,label,18)
        pos = 245
        for k,col in (("tp",GREEN),("fp",RUST)):
            w=m[k]*2
            fig.rect(pos,y-26,w,36,col)
            fig.text(pos+w/2,y,m[k],18,"white",600,"middle")
            pos += w
        fig.text(1104,y,f'{m["f1"]:.2%}',21,INK,600,"end")
    fig.footer("上图统计可选位置，下图统计实际输出。仅补充条件组是事后开发实验，增益集中在两份文件。")


def quality():
    results = read("问答路径实测")["metrics"]["preview"]
    fig = Figure(34,"问答字段完整度","181 个字段查询中，哪些能在候选图里完整找到",
                 "已给定条文版本和动作位置。片段集合必须与冻结参考完全相同，才计为完整。")
    for x,label,col in [(46,"完整匹配",GREEN),(270,"已返回但有差异",RUST),(548,"缺动作或缺值","#b9c8d6")]:
        fig.rect(x,148,16,16,col,2)
        fig.text(x+26,163,label,18,MUTED)
    fig.text(1104,163,"完整数 / 参考数",17,MUTED,500,"end")
    fields = [("actors","主体"),("conditions","条件"),("recipients","接收或被处理方"),
              ("materials","材料"),("times","时间"),("exceptions","例外"),("overall","合计")]
    for i,(k,label) in enumerate(fields):
        row=results[k]
        y=227+59*i
        if k=="overall":
            fig.line(46,y-39,1104,y-39,GRAY,1)
        fig.text(46,y,label,19,INK,700 if i==6 else 500)
        x=236
        for n,col in [(row["exact"],GREEN),(row["available"]-row["exact"],RUST),
                      (row["total"]-row["available"],"#d8e2eb")]:
            w=round(n/row["total"]*655,3)
            fig.rect(x,y-25,w,34,col)
            if w>24:
                fig.text(x+w/2,y,n,17,INK if col=="#d8e2eb" else "white",600,"middle")
            x+=w
        fig.text(1104,y,f'{row["exact"]} / {row["total"]}',20,INK,600,"end")
    fig.footer("例外仅有两个正例。相同条文可产生多个字段查询，不能把这些查询计作独立的最终问答题。")


if __name__ == "__main__":
    layers()
    extraction()
    quality()
