"""Render the offline three-column comparison from verified captures, with failures first."""
import argparse
from pathlib import Path
from urllib.parse import urlsplit

from .link_regression import ARCHIVE, REPORT, questions
from .link_results import CASES, calculate, lines, target
from .protocol import check, load, pack

GROUPS = dict(G='原跨条题',L='补充多跳',B='分支与款项',X='追溯边界',
              M='多要点',A='原文查询',P='部分有据',U='依据不足')
REASONS = {
    'G01':('省略文件名','原文只写“第八条”，旧图未收录这个同文件引用。'),
    'G02':('省略文件名','“第二十三条所列”没有紧邻“本规则”，旧图缺少这条边。'),
    'G05':('省略文件名','两处小数条号都缺少本文件前缀。第二跳还要保留字母和数字两级限定。'),
    'G08':('章节与空格','第一跳隔着章名，第二跳条号内有空格。两处都需要按原文定位。'),
    'L01':('并列引用','旧版只从第十五条读到了列举中的第六条，遗漏第十四条。'),
    'L02':('并列引用','两个条号并列且省略文件名。需要通过后一个条号继续查证。'),
    'L04':('并列引用','旧版可达两跳，但漏掉“和”之后的目标条号。跳数相同无法证明终点正确。'),
    'L05':('章节与空格','条号中的空格和换行阻断了两次匹配。'),
    'L08':('章节与空格','三次引用的数字和“条”之间均有空格。'),
    'L10':('章节与空格','第一、二跳有空格，末条能匹配也无法补足前两跳。'),
    'L11':('章节与空格','起点和中间条款使用“本章”或省略文件名，需要沿同一版本追溯。'),
    'B03':('款项定位','旧版未识别字母编号的款，无法限定查询起点。'),
    'B05':('并列引用','原文列出两个条号，要分别回查后才能答全。'),
    'X04':('款项定位','旧版要求重填已经给出的（b）款。应按该款检查并说明没有找到路径。'),
    'X09':('遗漏终点','旧版忽略了最后一个简写终点。两个终点须先请用户选定一个。'),
    'A03':('正文截短','只返回了部分原句，用户明确要求完整条文。'),
    'P04':('部分要点遗漏','无依据的后半问含“必须”，原校验连同能查证的前半问一起拦截。'),
}
for case in ['G07','L03','L06','L09','L12','B01']:
    REASONS[case] = ('方向误判','正向追溯被判成反向查询，尚未进入图查询就要求用户改写。')
NEGATIVE = {
    'X01':'明确请求反向查找。提示目前的查询方向。',
    'X02':'不应把正向链倒过来使用。',
    'X03':'不得借用第（三）项之外的引用。',
    'X04':'（b）款与（d）款不得互相替代。',
    'X05':'相同文件名和条号仍可能有多个版本。先消除歧义。',
    'X06':'不得将“条之一”截成整条。',
    'X07':'终点无法在指定跳数内到达，不能擅自多走一跳。',
    'X08':'超出三跳范围。说明限制，请用户调整跳数。',
    'X09':'一个起点和两个终点。先询问要查哪个终点。',
    'X10':'只引用整条不能证明原文直接指向特定编号项。',
}


def reference(key, tasks, rows):
    items, refs = [], {}
    if key in CASES:
        items.append(CASES[key]['reference'])
        for r in CASES[key]['sources']:
            refs[r['unit_id']] = '参考条文'
    elif key in NEGATIVE:
        expected = target(key,1,rows)
        items.extend([NEGATIVE[key], '应追问或提示查询限制。' if expected=='clarify' else '应明确本次未找到完整路径。'])
    else:
        for n in range(1,len(tasks)+1):
            order = target(key,n,rows)
            for uid in order:
                refs[uid] = '参考条文'
            prefix = f'第 {n} 轮　' if len(tasks)>1 else ''
            items.append(prefix+' → '.join(rows[u]['label'] for u in order))
        if key=='B05':
            items.append('还应列出第八条至第七条的直接引用。此项另由接口和界面测试核对。')
    return items,refs


def view(turns,checks):
    view_rows = []
    for t,score in zip(turns,checks,strict=True):
        name = {'source_only':'已核对原文','clarify':'需要补充','insufficient_path':'未找到路径',
                'partial':'仅能部分回答','empty':'未找到依据'}.get(t['status'],t['status'])
        info = []
        if t['paths']:
            info.append(f"核对 {len(t['paths'])} 条路径")
            info.append('正文逐跳标明证据' if score.get('refs') else '正文未逐跳标明证据')
        elif t.get('search'):
            info.append(f"已到达 {t['search']['reached']} 跳")
        citations = [[c['unit_id'],c['start'],c['end'],c['ref']] for c in t['citations']]
        handles = {c['unit_id']:c['ref'] for c in t['citations']}
        proof = [f"{handles[s['src']]} → {handles[s['dst']]}　{s['spans'][0][3]}"
                 for path in t['paths'] for s in path]
        view_rows.append(dict(ok=score['passed'],route=name,answer=t['answer'],choices=[],proof=proof,
                              scope=info,cites=citations))
    return view_rows


def records():
    summary = calculate()
    check(summary==load(REPORT/'results.json'),'First verify the paired runs')
    rows = load(ARCHIVE/'articles.json') | load(REPORT/'extras.json')
    runs = {name:{r['key']:r['turns'] for r in lines(name+'.jsonl')[1:-1]} for name in ('before','after')}
    items = []
    used = set()
    for q in questions():
        key = q['key']
        first,last = [view(runs[arm][key],summary[arm]['results'][key]) for arm in ('before','after')]
        fixed = all(t['ok'] for t in last)
        old_ok = all(t['ok'] for t in first)
        check(old_ok==(key not in REASONS),'Incorrect recorded reason '+key)
        reason,diagnosis = REASONS.get(key,('','旧版满足原评分条件。'))
        if key=='G06':
            diagnosis = '旧版结构化路径包含中间条款，回答正文却只写出了终点。'
        elif key=='G04':
            diagnosis = '两处引用指向同一条款，之前按两条路径展示。'
        points,refs = reference(key,q['messages'],rows)
        used.update(refs)
        for t in first+last:
            used.update(c[0] for c in t['cites'])
        if not fixed:
            note = '本轮未满足参考要求。请核对本轮实际回答和所引原文。'
        elif key[0] in 'GLB':
            note = '已按顺序核对全部目标条号、文档版本及引用位置，正文可按证据编号逐跳回查。'
        elif key[0]=='X':
            note = '本轮按预期停止或追问，没有给出未经核对的路径。'
        else:
            note = '本轮按原评估规则通过。仍需结合具体版本和条件阅读。'
        items.append(dict(key=key,group=GROUPS[key[0]],messages=q['messages'],reason=reason,
                          diagnosis=diagnosis,reference=points,sources=refs,note=note,
                          initial=first,latest=last,fixed=fixed))
    items.sort(key=lambda x:(x['fixed'],not x['reason'],list(GROUPS).index(x['key'][0]),x['key']))
    articles = {}
    for uid in sorted(used):
        r = rows[uid]
        url = urlsplit(r['url'])
        check(url.scheme in ('http','https') and url.hostname=='www.caac.gov.cn','Unexpected URL')
        articles[uid] = dict(title=r['title'],label=r['label'],page=r['page_start'],end=r['page_end'],
                             body=r['body_text'],url=r['url'])
    total = {k:summary['after'][k] for k in ('passed','sessions','turns')}
    total['citations'] = summary['after']['counts']['citations']
    stats = dict(total=total,names=GROUPS,baseline=summary['before']['groups'],final=summary['after']['groups'])
    return dict(items=items,articles=articles,stats=stats)


def render():
    """Reuse the earlier local comparison controls and styles, leaving its report unchanged."""
    template = Path(__file__).with_name('scope_review.html').read_text(encoding='utf8')
    original = Path(__file__).with_name('review.html').read_text(encoding='utf8')
    css = original.split('<style>',1)[1].split('</style>',1)[0]
    data = pack(records()).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    left = template.index('const groups=')
    right = template.index("get('statsbtn').onclick=",left)
    template = template[:left]+"""
const overview=Object.entries(stats.names).map(([id,label])=>{
 const a=stats.baseline[id],b=stats.final[id];
 return '<tr><td>'+txt(label)+'</td><td>'+a.passed+' / '+a.n+'</td><td>'+b.passed+' / '+b.n+'</td></tr>';
}).join('');
get('overview').innerHTML='<div class="table"><h2>同一题集前后对照</h2><table><thead><tr><th>题型</th><th>旧版通过</th><th>本轮通过</th></tr></thead><tbody>'+overview+
 '</tbody></table><p>同一组每轮都满足要求才记为通过。原评分检查路径与证据，另行核对正文能否逐跳回查。这些题已用于开发，结果仅反映定向回归表现。</p></div>';
"""+template[right:]
    template = template.replace('多轮对话回归验证','跨条引用与多跳回答').replace('首次','旧版')
    for old,new in [
        ("x.key.startsWith('T')?'补充首测':'原评估'","'旧版'"),
        ('会话保留　','查图记录　'),
        ('const sourceBody=Array.from(data', """const steps=turns.map((t,i)=>t.proof.length?
 '<h4>'+(turns.length>1?'第 '+(i+1)+' 轮 · ':'')+'逐跳引用片段</h4>'+
 t.proof.map(s=>'<p class="refpoint">'+txt(s)+'</p>').join(''):'').join('');
 const sourceBody=Array.from(data"""),
        ('+ref+live+', '+ref+steps+live+'),
        ('<h4 class="ok">本轮复核','<h4>本轮复核'),
        ("<h3>条文原文</h3>'+sourceBody+",
         """<h3>条文原文</h3>'+(sourceBody||'<p>本题核对查询边界。当前记录未引用条文。</p>')+"""),
        ('候选条文保留待核验标记。','同一条文可能有多处引用，原句位置见核验记录。'),
        ('__BASE_STYLE__',css),
        ('__RECORDS__',data)
    ]:
        check(template.count(old)==1,'Missing view placeholder '+old)
        template = template.replace(old,new)
    return template


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build',action='store_true')
    args = parser.parse_args()
    output = REPORT/'逐题核对.html'
    html = render()
    if args.build:
        output.write_text(html,encoding='utf8',newline='\n')
    check(output.read_text(encoding='utf8')==html,'Offline report changed')
    print('Offline report verified')


if __name__=='__main__':
    main()
