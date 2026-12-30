"""Recompute the path and textual coverage checks from two immutable public HTTP captures."""
import argparse
from collections import Counter
from contextlib import closing
import json
from math import ceil
from statistics import median

from .judge import inspect_turn, path_ok, verify_citation
from .link_regression import (ARCHIVE, LOCK, MIXED, RELEASE, REPORT, WORK, check_health,
                              questions, targets)
from .protocol import CROSS, check, fingerprint, load, norm, save_new, sha
from .scope_regression import source_hashes

CASES = {r['id']:r for r in load(ARCHIVE/'cases.json')}
EXTRA = targets()
OLD = 'fadf944f41fff62c536f1ea3970d4f8112f75240'
BASE_CODE = 'e6a66ce80c8a74aac7b06c1b7c8cc4c8b51c42a799e66955135eb34c9f58974b'
FIELDS = ('title','unit_id','label','source_id','section','doc_version_id','file_sha256',
          'body_sha256','body_text','page_start','page_end','url')


def lines(name):
    return list(map(json.loads,(REPORT/name).read_text(encoding='utf8').splitlines()))


def archive():
    """Copy only known public captures, and original texts that the first study did not include."""
    import caac_source_graph as sg
    REPORT.mkdir(exist_ok=True,parents=True)
    original = load(ARCHIVE/'articles.json')
    for src,dst in [('before.jsonl','before.jsonl'),('after-v9.jsonl','after.jsonl'),
                    ('mixed-v9.jsonl','mixed.jsonl'),('probe-v9.jsonl','probe.jsonl'),
                    ('ui-v9.jsonl','ui.jsonl'),('neo4j-before.jsonl','v1.json'),
                    ('neo4j.jsonl','v2.json')]:
        data = (WORK/src).read_text(encoding='utf8')
        check(not any(t in data for t in ('"token":','Authorization','sk-','"request_id":')),
              'Private field in '+src)
        with (REPORT/dst).open('x',encoding='utf8',newline='\n') as out:
            out.write(data)
    ids = {c['unit_id'] for arm in ('before','after') for event in lines(arm+'.jsonl')[1:-1]
           for turn in event['turns'] for c in turn['citations']}
    ids.update(c['unit_id'] for r in lines('ui.jsonl')[1:] for c in r['entry']['citations'])
    additions = {}
    with closing(sg.readonly()) as db:
        for uid in sorted(ids):
            record = sg.get_clause(db,uid)
            row = {k:record[k] for k in FIELDS}
            if uid in original:
                check(original[uid]==row,'Existing reference changed')
            else:
                additions[uid] = row
    save_new(REPORT/'extras.json',additions)
    save_new(REPORT/'questions.json',dict(tasks=questions(),extra=EXTRA,lock=LOCK))


def address(row):
    return '《'+row['title']+'》'+row['label']


def target(key,n,rows):
    if key in CASES:
        return [s['unit_id'] for s in CASES[key]['sources']]
    expected = EXTRA[key][1][n-1]
    if isinstance(expected,str):
        return expected
    ids = []
    for label in expected:
        matches = [uid for uid,row in rows.items() if norm(address(row))==norm(label)]
        check(len(matches)==1,'Reference source not unique: '+label)
        ids.append(matches[0])
    return ids


def tells_path(turn,path,rows,with_refs):
    """Independently read the visible answer, without consulting its coverage object."""
    citations = {c['unit_id']:c['ref'] for c in turn['citations']}
    ids = [path[0]['src']]+[s['dst'] for s in path]
    qualifiers = ['']+[s['qualifier'] for s in path]
    # Each line must be intelligible on its own. Check that the sequence is
    # printed in order with all restrictions, including a document change.
    for line in turn['answer'].splitlines():
        remaining = norm(line)
        previous = None
        for uid,scope in zip(ids,qualifiers,strict=True):
            row = rows[uid]
            label = (address(row) if previous and previous!=row['doc_version_id'] else row['label'])
            needle = norm(label+scope)
            if needle not in remaining:
                break
            remaining = remaining.split(needle,1)[1]
            if with_refs:
                ref = '['+citations[uid]+']'
                if ref not in remaining or '→' in remaining.split(ref,1)[0]:
                    break
                remaining = remaining.split(ref,1)[1]
            previous = row['doc_version_id']
        else:
            return True
    return False


def score(key,n,t,rows):
    citations = t['citations']
    identity = all(verify_citation(c,t,rows[c['unit_id']]) for c in citations)
    unique = len(citations)==len({c['ref'] for c in citations})==len({c['unit_id'] for c in citations})
    check(t['history_ok'] and identity and unique and len(citations)<=5,'Evidence mismatch '+key)
    goal = target(key,n,rows)
    if isinstance(goal,str):
        refused = not citations and not t['paths'] and t['status'] in ('clarify','insufficient_path')
        return dict(passed=refused and t['status']==goal,stopped=refused,expected=goal)
    if key in CASES:
        match = inspect_turn(CASES[key],key,n,t,rows)
        if not key.startswith('G'):
            return dict(passed=match['automation'],expected=match['need'],missing=match['missing'])
    paths = [p for p in t['paths'] if path_ok(p,goal,rows,citations)]
    tools = t['runtime'].get('tools',[])
    read = set(goal)<=set(t['retrieval'].get('read',[]))
    graph = any(e['tool']=='find_clause_paths' and e['backend']=='neo4j'
                and e['status']=='ok' and e['queries']>=len(goal)-1 for e in tools)
    verified = (bool(paths) and graph and read and t['decision']['action']=='answer'
                and not t['decision']['partial'])
    if key in CASES:
        check(verified==match['automation'],'Original graph scoring drift')
    text = verified and any(tells_path(t,p,rows,False) for p in paths)
    refs = text and any(tells_path(t,p,rows,True) for p in paths)
    return dict(passed=verified,expected='graph',text=text,refs=refs,hops=len(goal)-1)


def timing(values):
    return dict(n=len(values),median_ms=round(median(values),2),
                p95_ms=sorted(values)[ceil(.95*len(values))-1])


def evaluate(arm,rows,code=False):
    head,*events,tail = lines(arm+'.jsonl')
    baseline = arm=='before'
    tasks = questions()
    check(head['kind']=='start' and head['baseline']==baseline and head['locked']==LOCK and
          tail['kind']=='end' and tail['sessions']==len(events)==len(tasks),'Incomplete '+arm)
    check_health(head['health'],baseline)
    if baseline:
        check(fingerprint(head['code'])==BASE_CODE,'Wrong baseline')
    elif code:
        check(head['code']==source_hashes(),'Service code changed')
    scores,elapsed,meter,counts = {},[],Counter(),Counter()
    for task,event in zip(tasks,events,strict=True):
        key = task['key']
        check(event['key']==key and event['request_sha256']==fingerprint(task)
              and len(event['turns'])==len(task['messages']),'Wrong turn '+key)
        scores[key] = []
        for n,t in enumerate(event['turns'],1):
            s = score(key,n,t,rows)
            scores[key].append(s)
            counts['citations'] += len(t['citations'])
            counts['steps'] += sum(len(p) for p in t['paths'])
            counts['proofs'] += sum(len(s['spans']) for p in t['paths'] for s in p)
            if key[0] in 'GLB':
                elapsed.append(t['ms'])
            if t['paths']:
                check(t.get('link_release')==(CROSS if baseline else RELEASE),'Wrong graph in history')
                for path in t['paths']:
                    actual = [path[0]['src']]+[step['dst'] for step in path]
                    check(len(actual)==len(set(actual)) and path_ok(path,actual,rows,t['citations']),
                          'Invalid extra or cyclic path '+key)
                if not baseline:
                    check(all(tells_path(t,p,rows,True) for p in t['paths']),'Incomplete visible path '+key)
            inf = t['runtime'].get('inference',{})
            meter['chat'] += len(inf.get('chat_stages',[]))
            meter['embedding'] += inf.get('embeddings',0)
            meter['failed'] += inf.get('failed',0)+len(inf.get('rejected_stages',[]))
    check(sum(meter.values())==tail['calls'],'Request counter')
    groups = {}
    for group in 'GLBXAMPU':
        selected = {k:v for k,v in scores.items() if k.startswith(group)}
        failed = [k for k,v in selected.items() if not all(s['passed'] for s in v)]
        groups[group] = dict(n=len(selected),passed=len(selected)-len(failed),failures=failed)
    chains = [s for values in scores.values() for s in values if s['expected']=='graph']
    body = {h:dict(total=len(chunk),verified=sum(s['passed'] for s in chunk),
                   printed=sum(s['text'] for s in chunk),referenced=sum(s['refs'] for s in chunk))
            for h in ('1','2','3') if (chunk:=[s for s in chains if s['hops']==int(h)])}
    return dict(sessions=len(tasks),turns=sum(map(len,scores.values())),groups=groups,
                passed=sum(x['passed'] for x in groups.values()),chains=body,
                stopped=sum(s.get('stopped',False) for v in scores.values() for s in v),
                counts=dict(counts),calls=dict(meter),chain_latency=timing(elapsed),
                results=scores,code=fingerprint(head['code']))


def verify_ui(rows,expected_code):
    meta,*events = lines('ui.jsonl')
    check_health(meta['health'],False)
    check(fingerprint(meta['code'])==expected_code and len(events)==11,'UI example release or length')
    for i,event in enumerate(events,1):
        t = event['entry']
        check(t['revision']==i and t['link_release']==RELEASE,'Wrong UI revision')
        for c in t['citations']:
            orig = event['sources'][c['ref']]
            row = rows[c['unit_id']]
            check(row['body_text']==orig['source']['span'][2] and c['unit_id']==orig['source']['unit_id']
                  and c['focus']==orig['focus']==row['body_text'][c['start']:c['end']],'UI source mismatch')
        if i in (4,5):
            check(len(t['paths'])==(4 if i==4 else 3) and t['coverage']['distinct']==7,'Paging')
    pages = [s['entry']['paths'] for s in events[3:5]]
    check(len({p['steps'][0]['assertion'] for page in pages for p in page})==7,'Repeated branch')
    check(events[3]['entry']['paths']==events[5]['entry']['paths'],'Back navigation')
    check(events[6]['entry']['paths'][0]['steps']==pages[1][0]['steps'],'Global branch number')
    keys = [event['context']['path_keys'] for event in events[-3:]]
    check(keys[0]==keys[1][:1] and keys[1]==keys[2][:2] and len(keys[2])==3,'Wrong continuation')
    return len(events)


def verify_mixed(rows, expected_code):
    """Check path fidelity and the separately requested business content."""
    head,*records,end = lines('mixed.jsonl')
    check(head['messages']==MIXED and head['code']==expected_code and 'finished' in end,'Mixed capture')
    results = []
    for i,(r,key) in enumerate(zip(records,['G08','G07','G08','G05','G07'],strict=True),1):
        t = r['turn']
        goal = target(key,1,rows)
        c = t['citations']
        check(r['key']==f'Q{i:02}' and all(verify_citation(x,t,rows[x['unit_id']]) for x in c)
              and any(path_ok(p,goal,rows,c) and tells_path(t,p,rows,True) for p in t['paths']),
              'Mixed path or evidence mismatch')
        actual = t['answer']
        body = rows[goal[-1]]['body_text']
        if i in (1,3):
            first,second,_ = body.splitlines()[:3]
            valid = ((first in actual and second not in actual) if i==1 else
                     (second in actual and first not in actual))
        elif i==2:
            valid = t['decision']['partial'] and '差旅费' in t['unanswered'] and body not in actual
        elif i==4:
            intro = body.splitlines()[1]
            item = next(l for l in body.splitlines() if l.startswith('(3)'))
            valid = intro in actual and item in actual and '培训记录' not in actual
        else:
            valid = all(rows[uid]['body_text'] in actual for uid in goal)
        results.append(dict(key=r['key'],status=t['status'],passed=bool(valid and
                            t['status']==('partial' if i==2 else 'source_only'))))
    return results


def calculate(code=False):
    tasks = questions()
    check(fingerprint(load(REPORT/'questions.json'))==fingerprint(dict(tasks=tasks,extra=EXTRA,lock=LOCK)),
          'Questions or targets changed')
    originals = load(ARCHIVE/'articles.json')
    additions = load(REPORT/'extras.json')
    check(originals.keys().isdisjoint(additions),'Source collision')
    rows = originals | additions
    check(all(uid==r['unit_id'] and sha(r['body_text'])==r['body_sha256'] for uid,r in rows.items()),
          'Source text changed')
    old,new = load(REPORT/'v1.json'),load(REPORT/'v2.json')
    check(new['repeat']==0,'Duplicate graph installation')
    for graph,version in [(old,CROSS),(new['audit'],RELEASE)]:
        check(graph['verified'] and graph['release_id']==version and graph['published'] is False
              and graph['edges']==graph['inventory']['links_read'],'Neo4j inventory changed')
    outputs = {arm:evaluate(arm,rows,code) for arm in ['before','after']}
    from .link_probe import LOCK as PROBE_LOCK, verify
    probe = load(REPORT/'probe.json')
    check(fingerprint(probe)==PROBE_LOCK,'Probe changed')
    extra = verify(probe,REPORT/'probe.jsonl',code)
    check(extra['code']==outputs['after']['code'],'Different service in additional probe')
    delta = load(REPORT/'delta.json')
    check(delta['retained']==old['edges'] and delta['added']==new['audit']['edges']-old['edges']
          and delta['wider']==len(delta['widened_quotes']),'Incorrect projection delta')
    captures = ['before.jsonl','after.jsonl','ui.jsonl','questions.json','extras.json','v1.json','v2.json',
                'mixed.jsonl','probe.json','probe.jsonl','delta.json']
    return dict(lock=LOCK,baseline=OLD,releases=[CROSS,RELEASE],sources=len(additions),
                ui_turns=verify_ui(rows,outputs['after']['code']),additional=extra,
                mixed=verify_mixed(rows,outputs['after']['code']),
                files={f:sha((REPORT/f).read_text(encoding='utf8')) for f in captures},**outputs)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--archive',action='store_true')
    mode.add_argument('--verify',action='store_true')
    p.add_argument('--code',action='store_true')
    args = p.parse_args()
    if args.archive:
        archive()
    result = calculate(args.code)
    file = REPORT/'results.json'
    if args.archive:
        save_new(file,result)
    else:
        check(result==load(file),'Recalculation differs')
    print(json.dumps({k:{f:v for f,v in result[k].items() if f!='results'} for k in ('before','after')},
                     ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
