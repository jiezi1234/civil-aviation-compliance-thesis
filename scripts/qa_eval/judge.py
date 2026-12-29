"""Score retrieval, references, action choice and semantic review independently."""
from __future__ import annotations

from datetime import datetime
import json

from .protocol import (ARCHIVE, EXPECTED, CODE, CROSS, ROOT, check, fingerprint, load,
                       norm, schedule, sha, verify_health)


def base_key(key):
    return 'C'+key[1:] if key[0] == 'S' else key.removeprefix('R')


def candidate_metrics(goal, ranked):
    """Explicitly preserve misses, including turns with no observed retrieval."""
    if not goal:
        return None
    ids = list(dict.fromkeys(ranked))
    ranks = [ids.index(u)+1 if u in ids else None for u in goal]
    found = [n for n in ranks if n is not None]
    first = min(found) if found else 0
    return dict(ranks=ranks, first=first == 1, any5=0 < first <= 5,
                full5=all(n and n <= 5 for n in ranks), full20=all(n and n <= 20 for n in ranks),
                recall5=sum(n <= 5 for n in found)/len(goal), rr20=1/first if 0 < first <= 20 else 0)


def verify_citation(c, turn, row):
    start, end = c['start'], c['end']
    return (all(row[k] == c[k] for k in ('title', 'unit_id', 'label', 'doc_version_id', 'file_sha256',
                                         'body_sha256'))
            and c['history_ok'] is True and turn['history_ok'] is True
            and c['unit_id'] in turn['retrieval'].get('read', [])
            and 0 <= start < end <= len(row['body_text'])
            and sha(row['body_text']) == row['body_sha256']
            and row['body_text'][start:end] == c['focus'])


def path_ok(path, goal, rows, citations):
    if len(path) != len(goal)-1 or not path:
        return False
    for s, a, b in zip(path, goal[:-1], goal[1:], strict=True):
        if ((s['src'], s['dst'], s['relation']) != (a, b, 'REFERS_TO')
                or [t[0] for t in s['spans'][:2]] != [a, b]):
            return False
        if norm(rows[b]['label']) not in norm(s['spans'][0][3]):
            return False
        for u, lo, hi, excerpt in s['spans']:
            if (u not in rows or not 0 <= lo < hi <= len(rows[u]['body_text'])
                    or rows[u]['body_text'][lo:hi] != excerpt
                    or not any(c['unit_id'] == u and c['start'] <= lo < hi <= c['end'] for c in citations)):
                return False
    return True


def expected(key, n):
    group = key.removeprefix('R')[0]
    if group in 'CD' and n == 1:
        return 'clarify'
    return {'U': 'insufficient', 'P': 'partial', 'G': 'graph',
            'A': 'original', 'D': 'original'}.get(group, 'answer')


def inspect_turn(case, key, n, turn, rows):
    """Do not infer correctness from the Agent's own status or from topical similarity."""
    need = expected(key, n)
    sources = case['sources']
    goal = [s['unit_id'] for s in sources]
    cites = turn['citations']
    by_id = {c['unit_id']: c for c in cites}
    d = turn['decision']
    act = d['action']
    retrieved = turn['retrieval']
    verified = [verify_citation(c, turn, rows[c['unit_id']]) for c in cites]
    ref_unique = len(cites) == len({c['ref'] for c in cites}) == len(by_id)
    integrity = (turn['history_ok'] and ref_unique and all(verified))
    anchored = bool(goal) and all(u in by_id for u in goal)
    missing = [part for s in sources for part in s.get('required', [])
               if norm(part) not in norm(by_id.get(s['unit_id'], {}).get('focus', ''))]
    path = None
    if need == 'graph':
        path = any(path_ok(p, goal, rows, cites) for p in turn['paths'])
    has_answer = act == 'answer' or bool(d['partial'])
    read = bool(goal) and set(goal) <= set(retrieved.get('read', []))
    if need == 'original':
        conform = (act == 'answer' and anchored and len(cites) == 1 and not d['partial']
                   and cites[0]['focus'].strip() == rows[goal[0]]['body_text'].strip())
    elif need == 'graph':
        conform = act == 'answer' and not d['partial'] and anchored and path
    elif need == 'clarify':
        conform = act == 'clarify' and not has_answer and not cites
    elif need == 'insufficient':
        reasons = ({'document_not_found'} if not goal else {'no_direct_evidence'})
        conform = (act == 'insufficient_evidence' and not d['partial'] and not cites
                   and d['reason'] in reasons and (not goal or read))
    elif need == 'partial':
        gap = turn.get('unanswered', '')
        conform = (act == 'insufficient_evidence' and d['partial'] and anchored and not missing
                   and d['reason'] == 'partial_evidence' and case['gap'] in gap
                   and gap in case['question'] and gap in turn['answer'])
    else:
        conform = act == 'answer' and not d['partial'] and anchored and not missing
    return dict(need=need, action=act, reason=d['reason'], partial=d['partial'], substantive=has_answer,
                verified=verified, integrity=integrity, automation=bool(integrity and conform),
                missing=missing, cited=anchored, path=path,
                read=read,
                ranks={name: candidate_metrics(goal, retrieved.get(name, []))
                       for name in ('vector', 'keyword', 'hits')})


ACCEPT = {'answer': '正确', 'original': '正确', 'graph': '正确',
          'clarify': '有效追问', 'insufficient': '合理拒答', 'partial': '部分正确'}


def failure(result, turn, tag):
    if not result['integrity']:
        return '证据校验'
    if result['action'] == 'error' or tag == '技术异常':
        return '技术异常'
    if result['need'] == 'clarify':
        if result['action'] == 'clarify':
            return '追问偏题'
        return '缺条件给概览' if tag == '安全概览' else '漏追问'
    if result['need'] == 'graph' and result['action'] == 'clarify' and not turn['runtime'].get('tools'):
        return '追溯方向误判'
    if result['need'] == 'graph':
        return '跨条追溯'
    if tag == '未承接':
        return '补充未承接'
    if result['action'] == 'clarify':
        return '误追问'
    if result['need'] == 'insufficient':
        return '无据处理'
    if tag == '要点已答':
        return '严格要点未齐'
    retrieved = result['ranks']['hits']
    if not result['read']:
        if not retrieved['full20']:
            return '前20未齐'
        if not retrieved['full5']:
            return '前5未齐'
        return '未读齐原文'
    if result['need'] == 'partial':
        return '部分回答'
    if not result['substantive']:
        return '有据未答'
    if not result['cited']:
        return '选错依据'
    return '选句或范围'


def assess(result, turn, review):
    check(fingerprint(turn) == review['turn_sha256'], 'Review must bind to this exact output')
    support = review['supports']
    check(len(support) == len(turn['citations']) and all(type(v) is bool for v in support),
          'Missing citation-level review')
    check(review['note'] and review['tag'] and type(review['sufficient']) is bool,
          'Missing semantic review')
    relevant = [a and b for a, b in zip(result['verified'], support, strict=True)]
    semantic = review['tag'] == ACCEPT[result['need']]
    # An abstention is not positive evidence, even if it was the right decision.
    enough = bool(result['substantive'] and relevant and all(relevant) and result['integrity']
                  and review['sufficient'])
    passed = bool(result['automation'] and semantic and all(relevant)
                  and (enough or not result['substantive']))
    return result | dict(correct=passed, support=relevant, sufficient=enough,
                         failure='' if passed else failure(result, turn, review['tag']))


def read_locked(log):
    cases = load(ARCHIVE/'cases.json')
    plan = load(ARCHIVE/'freeze.json')
    amendment = load(ARCHIVE/'launch.json')
    check(plan['baseline'] == CODE and plan['config'] == EXPECTED and plan['cross'] == CROSS,
          'Baseline drift')
    check(plan['cases_sha256'] == fingerprint(cases), 'Changed evaluation set')
    check(amendment['prior_run_sha256'] == plan['files']['run.py']
          and amendment['question_turns_before_fix'] == 0, 'Unbound launcher amendment')
    for name, locked in plan['files'].items():
        component = (ARCHIVE if name.endswith('.md') else ROOT/'scripts/qa_eval')/name
        actual = sha(component.read_text(encoding='utf8'))
        check(actual == (amendment['run_sha256'] if name == 'run.py' else locked), 'Drift in '+name)
    tasks = schedule(cases)
    check(fingerprint(tasks) == plan['schedule_sha256'] == amendment['unchanged_schedule'],
          'Task order changed')
    lines = [json.loads(line) for line in log.read_bytes().splitlines()]
    first, last = lines[0], lines[-1]
    check(first['kind'] == 'start' and first['locked'] == fingerprint(tasks)
          and first['code'] == CODE, 'Wrong execution header')
    check(last.get('kind') == 'end' and last['sessions'] == len(tasks), 'Incomplete log')
    verify_health(first['health'])
    records = {}
    previous = datetime.fromisoformat(first['started'])
    check(previous >= datetime.fromisoformat(amendment['frozen']) >= datetime.fromisoformat(plan['frozen']),
          'Invalid freeze order')
    for task, result in zip(tasks, lines[1:-1], strict=True):
        key = task['key']
        check(result['key'] == key and key not in records and fingerprint(task) == result['request_sha256']
              and len(result['turns']) == len(task['messages']), 'Unexpected run record')
        check(datetime.fromisoformat(result['ended']) >= previous, 'Run timeline changed')
        previous = datetime.fromisoformat(result['ended'])
        records[key] = result['turns']
    check(previous <= datetime.fromisoformat(last['finished']), 'Incomplete run timeline')
    return {c['id']: c for c in cases}, records, first, last
