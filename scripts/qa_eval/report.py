"""Render the self-contained review view from the same rows used by the scorer."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from .judge import base_key
from .protocol import check, schedule

LABELS = dict(N='自然业务问法', M='多个要点', A='指定出处', G='跨条追溯', P='部分有据',
              U='缺少依据', D='缺文件名', C='缺业务条件')
ROUTES = dict(new='新问题', refine='补充原问题', cross_new='发起跨条查询', clarify='请说明查询方向')
TOOLS = dict(search_clauses='检索条文', lookup_entities='查找实体',
             find_clause_paths='查询图路径', get_clauses='读取原文')


def describe_turn(case, turn, score, review, rows):
    runtime = turn['runtime']
    calls = runtime.get('inference', {})
    tools = [f"{TOOLS.get(t['tool'], t['tool'])} · {t['backend']} · {t['status']} · "
             f"{t['count']} 项 · {t['elapsed_ms']} ms" for t in runtime.get('tools', [])]
    retr = turn['retrieval']
    ranks = []
    for i, src in enumerate(case['sources']):
        values = [(score['ranks'][ch]['ranks'][i] or '未列') if ch in retr else '未查'
                  for ch in ('vector', 'keyword', 'hits')]
        values += ['是' if src['unit_id'] in ids else '否' for ids in
                   (retr.get('read', []), [c['unit_id'] for c in turn['citations']])]
        ranks.append(dict(label=src['label'], values=values))
    paths = [[dict(srcLabel=rows[e['src']]['label'], dstLabel=rows[e['dst']]['label']) for e in p]
             for p in turn['paths'] if p]
    stats = (f"DeepSeek 对话 {len(calls.get('chat_stages', []))} 次 · "
             f"向量化 {calls.get('embeddings', 0)} 次 · 调用失败 {calls.get('failed', 0)} 次")
    return dict(answer=turn['answer'], ms=turn['ms'], citations=turn['citations'], paths=paths,
                route=ROUTES.get(turn['action'], turn['action']), score=score, review=review,
                tools=tools, stats=stats, ranks=ranks)


def sources(case, turns, rows):
    primary = {s['unit_id'] for s in case['sources']}
    alt = case.get('alternative', {}).get('unit_id')
    group = case['id'][0]
    marked = {}
    for n, t in enumerate(turns, 1):
        for c in t['citations']:
            kind = '候选' if t['decision']['action'] == 'error' else '引用'
            marked[c['unit_id']] = (f'第 {n} 轮{kind}', [c['start'], c['end']])
    ids = [s['unit_id'] for s in case['sources']]
    if alt:
        ids.append(alt)
    ids += list(marked)
    for uid in dict.fromkeys(ids):
        r = rows[uid]
        parts = urlsplit(r['url'])
        check(parts.scheme in {'https', 'http'} and parts.hostname in {'www.caac.gov.cn', 'caac.gov.cn'},
              'Unexpected source URL')
        desc = ('限定核对范围' if group == 'U' else '参考依据') if uid in primary else (
            '另一种情形' if uid == alt else '额外条文')
        caption, mark = marked.get(uid, ('未引用', None))
        yield dict(role='primary' if uid in primary else 'other', title=r['title'], label=r['label'],
                   page=r['page_start'], end=r['page_end'], url=r['url'], body=r['body_text'],
                   mark=mark, caption=f'{desc} · {caption}')


def diagnostic(key, diagnostics):
    """Describe only what a deterministic, post-run check actually showed."""
    if key in diagnostics['followups']:
        info = diagnostics['followups'][key]
        read = '首轮已读取区分两种情形所需的条文。' if info['both_read'] else '首轮未读齐区分两种情形所需的条文。'
        if info.get('replayed') == 'new' and all(x['route']=='refine' for x in info.get('options', [])):
            return read + '逐个传入原追问的选项都能延续上文，传入本题的自然回复却被当作新问题。'
        return read + ('用户补充按新问题处理。' if info['reply_route']=='new' else '用户补充已进入原会话的补充流程。')
    if key in diagnostics['documents']:
        doc = diagnostics['documents'][key]
        if doc['reply'] and not doc['reply']['exact'] and doc['quoted']['exact']:
            return f"解析得到{doc['reply']['value']}，把口语前缀也当作标题。直接用书名号包住文件名可以识别。"
    if key in diagnostics['addresses']:
        info = diagnostics['addresses'][key]
        if not info['direct'] and info['alternative']:
            return '改用“全文”时能触发整条原文查询，原问中的“完整条文”未触发这一路径。'
    if key in diagnostics['graph']:
        info = diagnostics['graph'][key]
        missing = [e['start']+' → '+e['end'] for e in info['edges'] if not e['linked']]
        if missing:
            return '固定图目录中缺少以下直接引用关系。' + '、'.join(missing)
        if info['reverse_match']:
            return f"图目录中两条关系均存在。“{info['reverse_match']}”触发了反向查询判断，未执行图检索。"
        return '图目录中包含参考路径的全部直接引用关系。'
    if 'domestic' in diagnostics['control_conflicts'].get(key, []):
        return '条件提取同时匹配了“国内承运人”和“境外发生”中的地点词，将主体属性误当成发生地点。'
    return ''


def render(cases, runs, rows, judged, notes, metrics, date, diagnostics):
    items = []
    for task in schedule(list(cases.values())):
        k = task['key']
        case = cases[base_key(k)]
        arm = {'S': 'control', 'R': 'repeat'}.get(k[0], 'main')
        turns = [describe_turn(case, t, score, review, rows)
                 for t, score, review in zip(runs[k], judged[k], notes[k], strict=True)]
        failure = next((s['failure'] for s in judged[k] if not s['correct']), '')
        reasons = list(dict.fromkeys(s['failure'] for s in judged[k] if s['failure']))
        if any(s['substantive'] and not all(s['support']) for s in judged[k]):
            reasons.append('引文不支持所问')
        items.append(dict(key=k, group=case['id'][0], arm=arm, question=task['messages'][0],
                          reasons=reasons, probe=diagnostic(k, diagnostics),
                          reply=case.get('reply', '') if len(turns) > 1 else '',
                          distinction=case.get('distinction', '') if len(turns) > 1 else '',
                          reference=case['reference'], gap=case.get('gap', ''), failure=failure,
                          turns=turns, sources=list(sources(case, runs[k], rows))))
    items.sort(key=lambda q: (('main', 'control', 'repeat').index(q['arm']), not q['failure'],
                              'CDGNMAPU'.index(q['group']), q['key']))
    bundle = dict(items=items, labels=LABELS, metrics=metrics, date=date)
    # Do not let user text, model output or the article text close the JSON script block.
    data = json.dumps(bundle, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    data = data.replace('<', r'\u003c').replace('>', r'\u003e').replace('&', r'\u0026')
    template = Path(__file__).with_name('review.html').read_text(encoding='utf8')
    check(template.count('__RECORDS__') == 1, 'Broken HTML placeholder')
    return template.replace('__RECORDS__', data)
