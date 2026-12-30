"""Recompute chapter 12 from fixed HTTP logs, without connecting to a model or database."""
import argparse
from collections import Counter, defaultdict
import json
from math import ceil
from statistics import median

from .judge import base_key, inspect_turn
from .protocol import ARCHIVE, check, fingerprint, load, save_new, sha, verify_health
from .resilience import LOCK, questions
from .scope_regression import source_hashes

RESULTS = ARCHIVE.parent/'12-稳定性验证'
CASES = {r['id']:r for r in load(ARCHIVE/'cases.json')}
ROWS = load(ARCHIVE/'articles.json') | load(RESULTS/'extras.json')


def duration(values):
    if not values:
        return None
    ordered = sorted(values)
    return dict(n=len(ordered),median_ms=round(median(ordered),2),
                p95_ms=ordered[ceil(.95*len(ordered))-1],max_ms=ordered[-1])


def records(name):
    raw = (RESULTS/name).read_text(encoding='utf8')
    header,*events,tail = map(json.loads,raw.splitlines())
    check(header['kind']=='start' and tail['kind']=='end' and header['locked']==LOCK,'Incomplete '+name)
    verify_health(header['health'])
    metadata = dict(sha256=sha(raw),code=fingerprint(header['code']),start=header['started'],end=tail['finished'])
    return metadata,events,tail


def inspect(key,number,turn):
    result = inspect_turn(CASES[base_key(key)],key,number,turn,ROWS)
    check(result['integrity'],f'History or source drift {key}/{number}')
    return result


def measure(name):
    meta,events,tail = records(name)
    durations, by_stage = [], defaultdict(list)
    outcomes, calls, statuses = Counter(), Counter(), Counter()
    missed, errors = [], []
    citations = 0
    for task,event in zip(questions(),events,strict=True):
        key = task['key']
        check(event['key']==key and event['request_sha256']==fingerprint(task)
              and len(event['turns'])==len(task['messages']),'Different request '+key)
        for n,turn in enumerate(event['turns'],1):
            result = inspect(key,n,turn)
            if not result['automation']:
                missed.append([key,n])
            if result['action']=='error':
                errors.append([key,n,result['reason']])
            outcomes[result['action']] += 1
            citations += len(turn['citations'])
            durations.append(turn['ms'])
            info = turn['runtime'].get('inference',{})
            calls.update(info.get('chat_stages',[]))
            calls['embedding'] += info.get('embeddings',0)
            calls['rejected'] += len(info.get('rejected_stages',[]))
            calls['failed'] += info.get('failed',0)
            for step in info.get('steps',[]):
                statuses[step['status']] += 1
                if step['status']!='skipped':
                    by_stage[step['stage']].append(step['elapsed_ms'])
    check(sum(calls.values())==tail['calls'] and len(events)==tail['sessions'],'Call/session count mismatch')
    if name!='before.jsonl':
        check(sum(map(len,by_stage.values()))==tail['calls'],'Stage count mismatch')
    return dict(**meta,sessions=len(events),latency=duration(durations),actions=dict(outcomes),
                auto_pass=len(durations)-len(missed),missed=missed,errors=errors,
                citations_checked=citations,requests=tail['calls'],calls=dict(calls),
                step_status=dict(statuses),stage_latency={k:duration(v) for k,v in by_stage.items()})


def drill(name):
    meta,events,tail = records(name)
    check([e['key'] for e in events]==['N49','C09','G04'],'Incomplete drill')
    tasks = {t['key']:t for t in questions()}
    summary = {}
    attempts, candidates, citations = Counter(), 0, 0
    for event in events:
        k = event['key']
        states,turns = event['states'],event['turns']
        messages = tasks[k]['messages']+['重试本题']
        for n,(message,turn,state) in enumerate(zip(messages,turns,states,strict=True),1):
            h = state['history'][-1]
            check(state['revision']==len(state['history'])==n and h['message']==message
                  and all(h[field]==turn[field] for field in ('status','decision','answer')),'Turn mismatch')
            result = inspect(k,min(n,len(messages)-1),turn)
            citations += len(turn['citations'])
            for step in turn['runtime'].get('inference',{}).get('steps',[]):
                if step['status']!='skipped':
                    attempts[step['stage']] += 1
            if n!=len(messages)-1:
                check(result['automation'],'Unexpected normal/recovery response '+k)
        failed,retry = turns[-2:]
        before,after = (state['context'] for state in states[-2:])
        reason = failed['decision']['reason']
        check(failed['decision']['action']=='error' and not failed['paths']
              and not failed.get('clarification'),'Unexpected answer during an outage')
        if event['problem']=='select':
            attempts['select'] -= 1  # exception injected before the SDK, never a real model call
            check(reason=='chat_timeout' and states[-2]['history'][-1].get('candidate_only')
                  and failed['citations'] and before['retry_query'] and before['root']==after['root']
                  and before.get('refinements')==after.get('refinements'),'Query or candidate changed')
            check(failed['runtime']['inference']['steps'][-1]['reason']=='chat_timeout','Missing stage fault')
            candidates += len(failed['citations'])
        else:
            check(reason=='graph_unavailable' and not failed['citations'] and retry['paths']
                  and before['retry_turn']['message']==messages[0],'Missing graph recovery')
        check(not after.get('retry_turn') and not after.get('retry_query'),'Stale retry')
        summary[k] = dict(reason=reason,candidates=len(failed['citations']),retry_ms=retry['ms'],
                          final_reason=retry['decision']['reason'])
    check(dict(attempts)==tail['calls'] and not tail['runtime']['active'] and
          not tail['runtime']['detached'],'Unaccounted requests or workers')
    return dict(**meta,sessions=summary,candidates=candidates,citations_checked=citations,
                actual_requests=dict(attempts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--write',action='store_true',help='Create summary once. Never overwrite an archive.')
    modes.add_argument('--verify',action='store_true',help='Verify the saved summary (default).')
    parser.add_argument('--code',action='store_true',help='Also check this checkout against the final backend.')
    args = parser.parse_args()
    summary = dict(lock=LOCK,articles=fingerprint(ROWS),
                   runs={k:measure(k+'.jsonl') for k in ('before','v1','after')},
                   drills={k:drill(k+'.jsonl') for k in ('drill','final-drill')})
    code = summary['runs']['after']['code']
    check(summary['drills']['final-drill']['code']==code,'Different final drill code')
    if args.code:
        check(fingerprint(source_hashes())==code,'Working backend differs from the final experiment')
    dest = RESULTS/'summary.json'
    if args.write:
        save_new(dest,summary)
    check(summary==load(dest),'Archived results or summary changed')
    for name,item in summary['runs'].items():
        print(name,item['auto_pass'],item['latency'],item['requests'],'requests',item['errors'])
    print('Recovery checks passed for both three-case drills')


if __name__=='__main__':
    main()
