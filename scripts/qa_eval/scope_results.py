"""Recompute the scoped regression offline, including unsuccessful development runs.

The original independent assessment remains immutable. Reviewed answers bind to the
exact recorded output. --code and --pages are optional checks against the workspace.
"""
import argparse
from datetime import datetime
import json

from .judge import base_key, inspect_turn, verify_citation
from .originals import check_originals, read_rows
from .protocol import (ARCHIVE, check, fingerprint, load, norm, save_new, sha, verify_health)
from .replay import ROW_FIELDS, digest
from .scope_regression import RESULTS, questions, source_hashes, transfer_cases

# The same cases are reused after a change. Never pool runs, pick a best answer or drop failures.
RUNS = ('v1-dialogue','v2-dialogue','v2-control','v3-transfer','v4-transfer','v4-control','v4-dialogue',
        'v5-control','v5-dialogue','v5-transfer')
FINAL = 'v5'
BASE_FILES = ('cases.json','articles.json','scores.json','run.jsonl','review.json')
TRANSFER_LOCK = 'ce3fb576b513a8954a2ef159d7f8cab699c135cdd0f707a9e2c772ff379b4188'


def recorded(name):
    arm = name.split('-')[1]
    tasks = questions(arm)
    records = [json.loads(line) for line in (RESULTS/(name+'.jsonl')).read_bytes().splitlines()]
    start,*sessions,end = records
    verify_health(start['health'])
    check(start['kind']=='start' and end['kind']=='end' and start['arm']==arm and
          len(tasks)==end['sessions']==len(sessions) and start['locked']==fingerprint(tasks),name+' schedule')
    if arm=='transfer':
        check(start['reference_lock']==fingerprint(transfer_cases())==TRANSFER_LOCK,'Transfer changed')
    previous = datetime.fromisoformat(start['started'])
    data = {}
    calls = 0
    for task,observed in zip(tasks,sessions,strict=True):
        key = task['key']
        turns = observed['turns']
        check(key==observed['key'] and fingerprint(task)==observed['request_sha256'] and
              key not in data and len(task['messages'])==len(turns),name+' '+key+' binding')
        finish = datetime.fromisoformat(observed['ended'])
        check(previous<=finish<=datetime.fromisoformat(end['finished']),name+' clock')
        previous = finish
        for t in turns:
            i = t['runtime'].get('inference',{})
            calls += (len(i.get('chat_stages',[]))+i.get('embeddings',0)+i.get('failed',0)
                      +len(i.get('rejected_stages',[])))
            check(t['ms']>=0 and len(t['retrieval'].get('read',[]))<=5,key+' budget')
        data[key] = turns
    check(calls==end['calls'] and calls<=440,'Model call accounting')
    return data, start['code'], calls


def sources(runs, original=False, pages=False):
    """Recover all citations, including wrong ones, independently of the Agent's reader."""
    cited = {c['unit_id'] for series in runs.values() for ts in series.values() for t in ts for c in t['citations']}
    refs = {e['source']['unit_id'] for spec in transfer_cases() for e in spec['expected'] if 'source' in e}
    uids = cited | refs
    rows = load(ARCHIVE/'articles.json')
    extra = RESULTS/'articles.json'
    if original or pages:
        raw = read_rows(uids)
        projected = {u:{k:r[k] for k in ROW_FIELDS} for u,r in raw.items()}
        if original:
            save_new(extra,{u:r for u,r in projected.items() if u not in rows})
        check(all(projected[u]==r for u,r in (rows | load(extra)).items() if u in uids),'Article mismatch')
        merged = {name+'/'+key:ts for name,s in runs.items() for key,ts in s.items()}
        audit = check_originals(raw,merged)
        if original:
            save_new(RESULTS/'originals.json',audit)
        check(audit==load(RESULTS/'originals.json'),'Original pages changed')
    more = load(extra)
    check(set(more)==uids-set(rows),'Missing or unexpected article')
    rows.update(more)
    originals = load(RESULTS/'originals.json')
    check(set(originals)==uids,'Missing audit')
    visual = load(RESULTS/'page-notes.json')
    expected = {u for u,v in originals.items() if v['body_match']!='normalized'
                or any(e['match']!='normalized' for e in v['excerpts'])}
    check(set(visual)==expected,'Page exceptions changed')
    for u,note in visual.items():
        check(note['note'] and note['file_sha256']==originals[u]['file_sha256']
              and note['page']==originals[u]['page']==originals[u]['end_page']
              and note['body_sha256']==originals[u]['body_sha256'],'Page review mismatch')
    for u in uids:
        r = rows[u]
        check(r['unit_id']==u and sha(r['body_text'])==r['body_sha256']==originals[u]['body_sha256']
              and originals[u]['file_verified'] and r['file_sha256']==originals[u]['file_sha256'],u)
    for task in transfer_cases():
        for e in task['expected']:
            s = e.get('source')
            if s:
                check(all(norm(x) in norm(rows[s['unit_id']]['body_text']) for x in s['required']),task['key'])
    return rows


def test_transfer(spec,n,t,rows):
    e = spec['expected'][n-1]
    need = e['need']
    decision = t['decision']
    cites = t['citations']
    declared = e.get('source',{})
    ref = declared.get('unit_id')
    chosen = next((c for c in cites if c['unit_id']==ref),{})
    missing = [s for s in declared.get('required',[]) if norm(s) not in norm(chosen.get('focus',''))]
    if need in ('answer','original'):
        right = (decision['action']=='answer' and chosen and not missing and not decision['partial'])
        if need=='original':
            right = right and len(cites)==1 and chosen['focus'].strip()==rows[ref]['body_text'].strip()
    elif need=='clarify':
        q = t.get('clarification',{})
        right = (decision['action']=='clarify' and not cites and not decision['partial']
                 and set(e['options'])<=set(q.get('options',[])) and (not e.get('slot') or q['slot']==e['slot']))
    else:
        check(need=='unknown','Unknown outcome')
        right = (decision['reason']=='unresolved_scope' and not cites and not t.get('refinements'))
    route = e.get('route','new' if n==1 else 'refine')
    root = spec['messages'][n-1 if route=='new' else 0]
    retained = (t['action']==route and t['root']==root and
                (not e.get('value') or [r['value'] for r in t['refinements']]==[e['value']]) and
                all(t['facts'].get(k)==v for k,v in e.get('facts',{}).items()) and
                (not e.get('comparison') or '假设' in t['answer']))
    return bool(right),retained,missing


def evaluate(name,records,rows,reviews):
    cases = {r['id']:r for r in load(ARCHIVE/'cases.json')}
    spec = {s['key']:s for s in transfer_cases()}
    result = {}
    final = name.startswith(FINAL+'-')
    for key,turns in records.items():
        checked = []
        for n,t in enumerate(turns,1):
            cites = t['citations']
            integrity = (t['history_ok'] and len(cites)==len({c['ref'] for c in cites})==len({c['unit_id'] for c in cites})
                         and all(verify_citation(c,t,rows[c['unit_id']]) for c in cites))
            if key.startswith('T'):
                right,retained,missing = test_transfer(spec[key],n,t,rows)
            else:
                c = cases[base_key(key)]
                judged = inspect_turn(c,key,n,t,rows)
                right = judged['automation']
                missing = [] if judged['need']=='clarify' else judged['missing']
                root = c['standalone'] if key.startswith('S') else c['question']
                retained = t['root']==root and t['action']==('new' if n==1 else 'refine')
                if n==2:
                    retained = retained and bool(t['refinements']) and t['refinements'][-1]['turn']==n
            semantic = None
            if final:
                note = reviews[key]
                check(note['sha256']==fingerprint(turns) and note['note'] and len(note['accept'])==len(turns)
                      and len(note['supports'])==len(turns), key+' review')
                supports = note['supports'][n-1]
                check(len(supports)==len(cites) and all(type(v) is bool for v in supports)
                      and type(note['accept'][n-1]) is bool,key+' review count')
                semantic = note['accept'][n-1] and all(supports)
            checked.append(dict(ok=bool(integrity and right and retained and semantic is not False),
                                evidence=integrity,context=retained,answer_check=right,missing=missing,
                                review=semantic,citations=len(cites)))
        result[key] = checked
    return result


def summarize(scores):
    return dict(sessions=len(scores),turns=sum(map(len,scores.values())),
                passed=sum(all(t['ok'] for t in ts) for ts in scores.values()),
                first=sum(ts[0]['ok'] for ts in scores.values()),
                failed=[k for k,v in scores.items() if not all(t['ok'] for t in v)],
                citations=sum(t['citations'] for ts in scores.values() for t in ts),
                bad_evidence=sum(not t['evidence'] for ts in scores.values() for t in ts))


def stats(arms):
    counts = {}
    for group in ('C','D','S','T'):
        current = {k:v for k,v in arms.items() if k.startswith(group)}
        if current:
            counts[group] = summarize(current)
            if group in ('C','D'):
                counts[group]['continued'] = sum(v[1]['context'] for v in current.values())
                counts[group]['second'] = sum(v[1]['ok'] for v in current.values())
    return counts


def baseline():
    manifest = load(ARCHIVE/'sha256.json')
    check(all(digest(ARCHIVE/f)==manifest[f] for f in BASE_FILES),'Independent archive changed')
    old_scores = load(ARCHIVE/'scores.json')
    old_actions = {x['key']:x['turns'] for x in map(json.loads,(ARCHIVE/'run.jsonl').read_bytes().splitlines())
                   if 'key' in x}
    results = {}
    for group in ('C','D','S'):
        keys = [k for k in old_scores if k.startswith(group)]
        item = dict(sessions=len(keys),passed=sum(all(t['correct'] for t in old_scores[k]) for k in keys),
                    first=sum(old_scores[k][0]['correct'] for k in keys))
        if group in ('C','D'):
            # Old logs did not retain roots. Only the logged action can be compared historically.
            item['refine_action'] = sum(old_actions[k][1]['action']=='refine' for k in keys)
            item['second'] = sum(old_scores[k][1]['correct'] for k in keys)
        results[group] = item
    return results


def reproduce(*, pages=False, code=False, original=False):
    histories,versions,calls = {},{},{}
    for name in RUNS:
        records,hashes,count = recorded(name)
        version = name.split('-')[0]
        check(versions.setdefault(version,hashes)==hashes,version+' code drift')
        histories[name],calls[name] = records,count
    if code:
        check(versions[FINAL]==source_hashes(),'Different QA runtime')
    rows = sources(histories,original=original,pages=pages)
    reviews = load(RESULTS/'review.json')
    final = {}
    by_run = {}
    scores = {}
    for name,records in histories.items():
        judged = evaluate(name,records,rows,reviews)
        scores[name] = judged
        by_run[name] = summarize(judged) | dict(calls=calls[name],code=fingerprint(versions[name.split('-')[0]]))
        if name.startswith(FINAL+'-'):
            check(not final.keys() & judged.keys(),'Repeated primary session')
            final.update(judged)
    check(set(reviews)==set(final),'Unmatched reviews')
    transfer = {}
    for session in transfer_cases():
        transfer.setdefault(session['group'],[]).append(session['key'])
    summary = dict(baseline=baseline(),runs=by_run,final=stats(final),
                   transfer={group:summarize({k:final[k] for k in keys}) for group,keys in transfer.items()},
                   total=summarize(final))
    return scores,summary


def manifest():
    names = [name+'.jsonl' for name in RUNS]
    names += ['articles.json','originals.json','page-notes.json','transfer.json','review.json','scores.json','metrics.json']
    return {name:digest(RESULTS/name) for name in sorted(names)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--verify',action='store_true',help='Verify the checked-in archive')
    mode.add_argument('--build',action='store_true',help='Build a new archive once, from measurements and reviews')
    parser.add_argument('--code',action='store_true',help='Also require the same Agent source files')
    parser.add_argument('--pages',action='store_true',help='Also require original project files and PDF extraction')
    args = parser.parse_args()
    if args.verify:
        check(load(RESULTS/'sha256.json')==manifest(),'Archive changed')
    scores,metrics = reproduce(code=args.code,pages=args.pages,original=args.build)
    if args.build:
        save_new(RESULTS/'scores.json',scores)
        save_new(RESULTS/'metrics.json',metrics)
        save_new(RESULTS/'sha256.json',manifest())
    else:
        check(scores==load(RESULTS/'scores.json') and metrics==load(RESULTS/'metrics.json'),'Changed score')
    for name,item in metrics['runs'].items():
        print(name,item['passed'],'/',item['sessions'],item['failed'])
    print('final',metrics['total'])


if __name__=='__main__':
    main()
