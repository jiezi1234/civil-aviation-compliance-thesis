"""Build the offline before/after view without changing the initial evaluation."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from .judge import base_key
from .protocol import ARCHIVE, check, load
from .scope_regression import RESULTS, questions, transfer_cases
from .scope_results import FINAL, manifest, recorded

GROUPS = {'C':'业务条件','D':'文件名','S':'单轮对照','T':'补充验证'}
ROUTES = {'new':'新问题','refine':'承接原问','source':'回查原文','followup':'追问引用','unclear':'未明确'}
EARLY = {
    'T01':('步骤混淆','未识别颁发批准函，补充后换题且引用了其他文件。'),
    'T02':('步骤混淆','首轮给出材料补正这个选项，遗漏与审查相邻的颁函阶段。'),
    'T03':('漏追问','同一发布页有两个附件，首轮直接采用了委任代表的期限。'),
    'T13':('要点遗漏','更正前只引临时通行证的天数上限，遗漏工作任务时限。'),
}


def prepare():
    check(manifest()==load(RESULTS/'sha256.json'),'Verify the archive first')
    cases = {c['id']:c for c in load(ARCHIVE/'cases.json')}
    spec = {item['key']:item for item in transfer_cases()}
    old = {o['key']:o['turns'] for o in map(json.loads,(ARCHIVE/'run.jsonl').read_bytes().splitlines()) if 'key' in o}
    old.update(recorded('v3-transfer')[0])
    early = load(ARCHIVE/'scores.json')
    before_notes = load(ARCHIVE/'review.json')['records']
    reviews = load(RESULTS/'review.json')
    results = load(RESULTS/'scores.json')
    rows = load(ARCHIVE/'articles.json') | load(RESULTS/'articles.json')
    articles,items = {},[]

    def remember(uid):
        r = rows[uid]
        parsed = urlsplit(r['url'])
        check(parsed.hostname in ('caac.gov.cn','www.caac.gov.cn') and parsed.scheme in ('https','http'),
              'Unexpected URL')
        articles[uid] = dict(body=r['body_text'],label=r['label'],title=r['title'],url=r['url'],
                             page=r['page_start'],end=r['page_end'])

    def view(turns,checks):
        compact = []
        for t,grade in zip(turns,checks,strict=True):
            for c in t['citations']:
                remember(c['unit_id'])
            compact.append(dict(answer=t['answer'],route=ROUTES.get(t['action'],t['action']),
                                ok=grade.get('ok',grade.get('correct')),
                                choices=t.get('clarification',{}).get('options',[]),
                                scope=[r['value'] for r in t.get('refinements',[])],
                                calls=len(t['runtime'].get('inference',{}).get('chat_stages',[])),
                                hints=t['decision']['action']=='error',
                                cites=[[c['unit_id'],c['start'],c['end'],c['ref']] for c in t['citations']]))
        return compact

    for arm in ('dialogue','control','transfer'):
        name = FINAL+'-'+arm
        latest = recorded(name)[0]
        for task in questions(arm):
            k = task['key']
            refs = {}
            if k in spec:
                current = spec[k]
                summary = current['focus']
                before = results['v3-transfer'][k]
                reason,why = EARLY.get(k,('','首轮补充验证已覆盖预设要求。'))
                check(bool(reason)==any(not t['ok'] for t in before),k+' initial diagnosis')
                facts = []
                for i,e in enumerate(current['expected'],1):
                    if 'source' in e:
                        src = e['source']
                        refs[src['unit_id']] = '参考依据'
                        point = ('整条原文' if e['need']=='original' else '、'.join(src['required']))
                    elif 'options' in e:
                        point = '待区分'+'、'.join(e['options'])
                    else:
                        point = '无法确定，不替用户选择'
                    facts.append(f'第 {i} 轮应核对{point}' if 'source' in e else f'第 {i} 轮{point}')
            else:
                c = cases[base_key(k)]
                for s in c['sources']:
                    refs[s['unit_id']]='参考依据'
                if k.startswith('C'):
                    refs.setdefault(c['alternative']['unit_id'],'另一种情形')
                before = early[k]
                reason = next((s['failure'] for s in before if not s['correct']),'')
                why = ' '.join(r['note'] for r in before_notes[k])
                summary = c['distinction'] if k[0]=='C' else GROUPS[k[0]]
                facts = [c['reference']]
            for uid in refs:
                remember(uid)
            items.append(dict(key=k,group=GROUPS[k[0]],messages=task['messages'],summary=summary,
                              reason=reason,diagnosis=why,reference=facts,sources=refs,note=reviews[k]['note'],
                              initial=view(old[k],before),latest=view(latest[k],results[name][k])))
    items.sort(key=lambda q:(not q['reason'],q['key']))
    return dict(items=items,articles=articles,stats=load(RESULTS/'metrics.json'))


def render():
    template = Path(__file__).with_name('scope_review.html').read_text(encoding='utf8')
    original = Path(__file__).with_name('review.html').read_text(encoding='utf8')
    css = original.split('<style>',1)[1].split('</style>',1)[0]
    data = json.dumps(prepare(),ensure_ascii=False,separators=(',',':'),allow_nan=False)
    data = data.replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    check(template.count('__RECORDS__')==template.count('__BASE_STYLE__')==1,'Incomplete template')
    return template.replace('__BASE_STYLE__',css).replace('__RECORDS__',data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build',action='store_true',help='Write the offline HTML file')
    args = parser.parse_args()
    dest = RESULTS/'逐题核对.html'
    html = render()
    if args.build:
        dest.write_text(html,encoding='utf8',newline='\n')
    check(dest.read_text(encoding='utf8')==html,'Review page drift')
    print('Offline review verified')


if __name__=='__main__':
    main()
