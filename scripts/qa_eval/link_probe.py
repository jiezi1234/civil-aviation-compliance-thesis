"""Extra checks chosen from source texts without using graph edges or generated answers."""
import argparse
from collections import defaultdict
from contextlib import closing
from pathlib import Path
import json
import re
from qa_eval.protocol import ARCHIVE, check, fingerprint, load, norm, now, pack, save_new, sha
from qa_eval.link_regression import REPORT, WORK, check_health, development_client
from qa_eval.run import api, observe, session
from qa_eval.scope_regression import source_hashes

SEED = 'qa-links-text-probe-2026-12-30'
LABEL = r"第(?:[一二三四五六七八九十百千零〇]+|\d+(?:\.\d+)?)条"
LITERAL = re.compile(r"(?:本(?:规定|规则|法|办法|章|程序|条例)|按照|满足|违反|符合|参照|具有|发生|根据|见|依照|、|和)"
                     rf"(?P<label>{LABEL})(?=规定|的要求|要求|所述|所列|所规定|办理|执行|、|和第|的规定|,)")
EXTRA_FILES = (ARCHIVE/'articles.json',ARCHIVE.parent/'11-上下文承接/articles.json',
               ARCHIVE.parent/'12-稳定性验证/extras.json',REPORT/'extras.json')


def pool(rows):
    seen = [row for path in EXTRA_FILES for row in load(path).values()]
    excluded = {norm(r['title']) for r in seen}
    excluded_sources = {r['source_id'] for r in seen}
    by_label = defaultdict(list)
    for row in rows.values():
        by_label[norm(row['title']), norm(row['label'])].append(row)
    found = {}
    for uid, row in rows.items():
        name = norm(row['title'])
        if (name in excluded or row['source_id'] in excluded_sources or '《' in name
                or '决定' in name or '修改' in name or '修订' in name):
            continue
        label = norm(row['label'])
        if len(by_label[name,label]) != 1:
            continue
        body = norm(row['body_text'])
        if not body.startswith(label) or '《' in body or '》' in body:
            continue
        for m in LITERAL.finditer(body):
            dest = m['label']
            candidates = by_label[name,dest]
            if label==dest or len(candidates) != 1:
                continue
            next_row = candidates[0]
            if (row['doc_version_id'] != next_row['doc_version_id']
                    or not norm(next_row['body_text']).startswith(dest)):
                continue
            priority = sha(SEED+uid+dest)
            proof = body[max(0,m.start()-8):m.end()+10]
            if name not in found or priority<found[name][0]:
                found[name]=(priority,uid,next_row['unit_id'],proof)
    return sorted(found.values())



def prepare(rows):
    """For each literal reference, also try an existing but unmentioned destination in the same file."""
    by_version = defaultdict(list)
    for r in rows.values():
        if re.fullmatch(LABEL, norm(r['label'])) and norm(r['body_text']).startswith(norm(r['label'])):
            by_version[r['doc_version_id']].append(r)
    articles, pairs = {}, []
    for n, (_, uid, dest, quote) in enumerate(pool(rows), 1):
        row = rows[uid]
        candidates = by_version[row['doc_version_id']]
        body = norm(row['body_text'])
        choices = []
        for item in candidates:
            label = norm(item['label'])
            # Reject even partial mentions in enumerations or ranges.
            if (label[1:-1] not in body and len([v for v in candidates if norm(v['label']) == label]) == 1
                    and len(label) >= 3):
                choices.append(item['unit_id'])
        alt = min(choices, key=lambda i: sha(SEED+'control'+uid+i))
        for address in (uid, dest, alt):
            articles[address] = {k:rows[address][k] for k in ('unit_id', 'source_id', 'doc_version_id',
                                 'file_sha256','body_sha256','title','label','body_text')}
        start = f"《{row['title']}》{norm(row['label'])}"
        for key, target in [('Y', dest), ('Z', alt)]:
            q = '从'+start+'到'+norm(rows[target]['label'])+'有一跳引用链吗？'
            pairs.append(dict(key=f'{key}{n:02}', src=uid, dst=target, quote=quote if key=='Y' else '',
                              messages=[q]))
    return dict(seed=SEED, sources=articles, questions=pairs)


LOCK = '571d44e70bf02d5f59b7432a420ae51cf5c9b60e1fc7e10127f8801ff5d83d87'


def collect(data, outfile):
    """No expected label or original text is sent to the service."""
    with development_client() as (client,index), outfile.open('x', encoding='utf8', newline='\n') as out:
        health = api(client,'GET','/health')
        check_health(health, False)
        code = source_hashes()
        out.write(pack(dict(health=health, code=fingerprint(code), lock=LOCK, started=now()))+'\n')
        observed = {}
        with observe(index, observed):
            for task in data['questions']:
                turn, = session(client, task, observed)
                out.write(pack(dict(key=task['key'], request=fingerprint(task), turn=turn))+'\n')
                out.flush()
                print(task['key'], turn['status'], flush=True)
        check(code==source_hashes() and health==api(client,'GET','/health'), 'Changed during probe')
        out.write(pack(dict(finished=now()))+'\n')


def verify(data, filename, code=False):
    from qa_eval.judge import path_ok, verify_citation
    from qa_eval.link_results import tells_path
    head, *records, end = map(json.loads, filename.read_text(encoding='utf8').splitlines())
    check_health(head['health'], False)
    check(head['lock']==LOCK and 'finished' in end, 'Incomplete probe')
    if code:
        check(head['code']==fingerprint(source_hashes()),'Service code changed')
    rows = data['sources']
    failures = {}
    totals = {'Y':0, 'Z':0}
    calls = 0
    for test,record in zip(data['questions'], records, strict=True):
        key = test['key']
        t = record['turn']
        check(record['key']==key and record['request']==fingerprint(test) and t['history_ok'], 'Drift '+key)
        src,dst = test['src'],test['dst']
        check(rows[src]['doc_version_id']==rows[dst]['doc_version_id'], 'Mixed versions')
        body,dest = norm(rows[src]['body_text']),norm(rows[dst]['label'])
        check((test['quote'] in body and dest in test['quote']) if key[0]=='Y' else dest[1:-1] not in body,
              'Goal unsupported by source '+key)
        c = t['citations']
        stats = t['runtime'].get('inference',{})
        calls += len(stats.get('chat_stages',[])) + stats.get('embeddings',0) + stats.get('failed',0)
        if key[0]=='Y':
            ok = (t['decision']['action']=='answer' and not t['decision']['partial']
                  and all(r['unit_id'] in rows and verify_citation(r,t,rows[r['unit_id']]) for r in c)
                  and {r['unit_id'] for r in c}=={src,dst}
                  and any(path_ok(p,[src,dst],rows,c) and tells_path(t,p,rows,True) for p in t['paths'])
                  and any(e['tool']=='find_clause_paths' and e['backend']=='neo4j' and e['queries']>0
                          for e in t['runtime']['tools']))
        else:
            ok = (t['status']=='insufficient_path' and not c and not t['paths'])
        if ok:
            totals[key[0]] += 1
        else:
            failures[key] = t['status']
    return dict(pairs=len(records)//2, correct=totals, failures=failures, calls=calls,
                code=head['code'], result_sha256=sha(filename.read_text(encoding='utf8')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--prepare',action='store_true')
    mode.add_argument('--collect',action='store_true')
    mode.add_argument('--verify',action='store_true')
    parser.add_argument('--manifest',type=Path,default=REPORT/'probe.json')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--code',action='store_true')
    args = parser.parse_args()
    if args.prepare:
        import caac_source_graph as sg
        from qa_dev.cross_index import eligible
        with closing(sg.readonly()) as db:
            rows,_ = eligible(db)
        data = prepare(rows)
    else:
        data = load(args.manifest)
    check(fingerprint(data)==LOCK,'Probe changed')
    if args.prepare:
        save_new(args.manifest,data)
        print(LOCK)
        return
    path = args.output or (WORK if args.collect else REPORT)/'probe.jsonl'
    if args.collect:
        collect(data,path)
    print(pack(verify(data,path,args.code)))


if __name__=='__main__':
    main()
