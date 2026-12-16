"""Verify the second-pass files against the original queue and database."""
import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from caac_quality import BASE, OUT, digest, tag


def read_csv(folder,name):
    with (folder/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
        yield from csv.DictReader(f)


def check(out):
    if not __debug__:
        raise RuntimeError('Run without -O')
    stats = json.loads((out/'复核报告.json').read_bytes())
    todo = list(read_csv(OUT,'有效目录待复核'))
    results = list(read_csv(out,'逐条复核'))
    ids = {r['单元ID'] for r in results}
    assert len(ids)==len(results)==len(todo)==stats['待查输入']==5121
    assert stats['复核结果']==Counter(r['复核分流'] for r in results)
    for old,new in zip(todo,results,strict=True):
        assert all(old[k]==new[k] for k in ['单元ID','原文哈希','来源ID','条号','原件链接'])
        assert old['复核信号']==new['原复核信号'] and new['判断依据或下一步']
    assert list(read_csv(out,'继续核查'))==[r for r in results if r['复核分流']=='继续核查']
    passed = {r['单元ID'] for r in results if r['复核分流']=='补充试抽取'}
    with (OUT/'试抽取.jsonl').open(encoding='utf8') as f:
        original = {r['unit_id']:(r['source_id'],tag(r['label'])) for r in map(json.loads,f)}
    assert not ids.intersection(original)
    keys = set(original.values())
    commas = defaultdict(set)
    glyphs = Counter()
    for row in read_csv(out,'字形证据'):
        uid = row['单元ID']
        assert uid in ids
        glyphs[row['判读结果']] += 1
        if row['判读结果']=='，':
            assert row['字体']=='GW-E-BX' and row['字形编号'].isdigit()
            commas[uid].add(int(row['原文偏移']))
        elif uid in passed:
            assert row['判读结果']=='原页确认数字９'
    assert glyphs==stats['字形计数']
    changes = 0
    with closing(sqlite3.connect((BASE/'corpus.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db, \
            (out/'补充试抽取.jsonl').open(encoding='utf8') as f:
        for rec in map(json.loads,f):
            uid = rec['unit_id']
            passed.remove(uid)
            key = rec['source_id'], tag(rec['label'])
            assert key not in keys and rec['review_status']=='pending'
            keys.add(key)
            old, source = db.execute('SELECT body_text,source_id FROM units WHERE unit_id=?',(uid,)).fetchone()
            assert source==rec['source_id'] and digest(old)==rec['source_body_sha256']
            chars = list(old)
            for i in commas[uid]:
                assert chars[i]=='９'
                chars[i]='，'
                changes+=1
            text = rec['body_text']
            assert text==''.join(chars) and digest(text)==rec['body_sha256']
            stop = 0
            for chunk in rec['chunks']:
                a,b,c = (chunk[k] for k in ('evidence_start','evidence_end','context_end'))
                assert 0<=c<=a and stop<=a<b<=len(text) and not text[max(c,stop):a].strip()
                assert chunk['search_text']==(text[:c]+'\n' if c else '')+text[a:b]
                stop=b
            assert stop and not text[stop:].strip()
    assert not passed and stats['补充集改正逗号数']==changes
    assert len(original)==stats['首轮试抽取']
    assert len(original)+stats['复核结果']['补充试抽取']==stats['合计试抽取']
    print('Verified',len(ids),'rows,',changes,'comma edits,',stats['合计试抽取'],'trial candidates')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=BASE.parent/'recheck-2026-12-15')
    check(parser.parse_args().out)
