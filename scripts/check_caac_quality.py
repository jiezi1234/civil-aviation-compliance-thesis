"""Verify the quality exports and the seven page-based boundary regression cases."""
from collections import Counter
from pathlib import Path
import argparse
import csv
import hashlib
import json
import sqlite3
from contextlib import closing

from caac_quality import BASE, OUT, digest, tag, norm, number


def table(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        yield from csv.DictReader(f)


def read(path):
    with path.open(encoding='utf8') as f:
        yield from map(json.loads,f)


def check(base, out):
    if not __debug__:raise RuntimeError('Run without -O')
    assert [number(t) for t in ('第十条','第一百零二条','第１２条','第21.137条')] == [10,102,12,None]
    report=json.loads((out/'质量报告.json').read_bytes())
    detail={}
    for r in table(out/'条款质量明细.csv'):
        uid=r['单元ID']
        assert uid not in detail
        detail[uid]=(r['来源ID'],r['处理'],r['目录状态'],r['建议替代ID'],r['原文哈希'])
    stats=report['stats']
    assert len(detail)==stats['rows']
    assert Counter(r[1] for r in detail.values())==report['decisions']
    for sid,decision,status,other,_ in detail.values():
        assert (status=='有效')==(decision!='历史分存')
        for target in filter(None,other.split('|')):
            assert detail[target][0]==sid
    todo=list(table(out/'有效目录待复核.csv'))
    assert len(todo)==report['decisions']['待复核']
    assert {r['单元ID'] for r in todo}=={k for k,v in detail.items() if v[1]=='待复核'}
    assert sum(1 for _ in table(out/'跨载体边界分歧.csv'))==stats['boundary_pairs']
    assert sum(1 for _ in table(out/'条号顺序复核.csv'))==stats['sequence_alerts']
    seen=set()
    sample_ids=set()
    fixes={}
    for r in read(out/'边界修复记录.jsonl'):
        uid=r['unit_id']
        assert detail[uid][4]==digest(r['original_text'])==r['original_sha256']
        if r['corrected_text']:assert digest(r['corrected_text'])==r['corrected_sha256']
        fixes[uid]=r
    count=0
    keys=set()
    with closing(sqlite3.connect((base/'corpus.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        def original(uid):
            return db.execute('SELECT body_text FROM units WHERE unit_id=?',(uid,)).fetchone()[0]
        for r in fixes.values():
            if r['action']=='改用完整载体':
                assert norm(r['original_text']+original(r['linked_ids'][0]))==norm(original(r['use_instead']))
            elif r['action']=='并条改用分条':
                assert norm(r['original_text'])==norm(''.join(map(original,r['linked_ids'])))
        for r,excel in zip(read(out/'试抽取.jsonl'),table(out/'试抽取.csv'),strict=True):
            uid=r['unit_id']
            text=r['body_text']
            assert uid not in seen and detail[uid][1]=='可试抽'
            assert r['catalog_status']=='有效' and r['review_status']=='pending'
            assert uid==excel['单元ID'] and text==excel['建议正文']
            assert digest(text)==r['body_sha256'] and detail[uid][4]==r['source_body_sha256']
            assert norm(text).startswith(norm(r['label'])) and norm(text)!=norm(r['label'])
            if r['edit']:
                assert fixes[uid]['corrected_text']==text
                if r['edit']=='原页合句':
                    assert text==''.join(map(original,r['source_unit_ids']))
                elif r['edit']=='附录分离':
                    assert original(uid).startswith(text+'\n附录')
                else:raise ValueError(r['edit'])
            else:
                assert r['body_sha256']==r['source_body_sha256']
            for alternate in r['alternate_ids']:
                assert detail[alternate][3]==uid
            end=0
            for ch in r['chunks']:
                l=ch['context_end']; a=ch['evidence_start']; b=ch['evidence_end']
                assert end<=a and 0<=l<=a<b<=len(text) and not text[max(l,end):a].strip()
                assert (text[:l]+'\n' if l else '')+text[a:b]==ch['search_text']
                count+=1
                end=b
            assert not text[end:].strip()
            key=(r['source_id'],tag(r['label']))
            assert key not in keys
            keys.add(key)
            if r['development_sample']:sample_ids.add(r['development_sample'])
            seen.add(uid)
    assert count==stats['trial_chunks'] and seen=={k for k,v in detail.items() if v[1]=='可试抽'}
    assert sample_ids==set(json.loads((base/'sample-check.json').read_bytes()))
    assert not {r['单元ID'] for r in table(out/'首轮人工核对.csv')}.intersection(
        x['unit_id'] for x in report['samples'].values())
    for suffix,label in [('8466','第一条'),('8466','第三十五条'),('8466','第三十八条'),
                         ('8471','第五十四条'),('8471','第五十五条'),('8487','第二十条')]:
        assert ('caac-mhgz-20151102_'+suffix,label) in keys
    assert ('caac-mhgz-20240313_223201','第21.307条') in keys
    assert ('caac-flfg-20151029_2787','第三十一条') in keys
    assert not any(sid.startswith('caac-bzgf-') for sid,_ in keys)
    print(f'PASS {len(detail)} rows, {len(keys)} trial articles, {count} chunks, {len(sample_ids)} reference samples')
    for f in sorted(out.iterdir()):
        if f.is_file() and f.suffix in ('.csv','.jsonl','.json'):
            with f.open('rb') as fp: print(hashlib.file_digest(fp,'sha256').hexdigest(),f.name)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,default=BASE)
    parser.add_argument('--out',type=Path,default=OUT)
    args=parser.parse_args()
    check(args.base,args.out)
