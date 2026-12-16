"""Check third-pass coverage, provenance, counts, changes and recovered block spans."""
import argparse
import gzip
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from caac_review3 import BASE, OUT, SECOND, THIRD, csv_rows, PASS, MORE
from caac_quality import digest, norm, tag, number
from caac_segment import clean


def lines(out,name):
    with (out/(name+'.jsonl')).open(encoding='utf8') as f:
        yield from map(json.loads,f)


def check(out):
    if not __debug__:
        raise RuntimeError('Assertions required')
    report = json.loads((out/'复核报告.json').read_bytes())
    todo = csv_rows(SECOND,'继续核查')
    rows = csv_rows(out,'逐条复核')
    ids = {x['单元ID']:x for x in rows}
    assert len(ids)==len(rows)==len(todo)==report['输入行数']==2039
    for orig,new in zip(todo,rows,strict=True):
        assert all(orig[k]==new[k] for k in ('单元ID','原文哈希','文件哈希','来源ID','条号','原件链接'))
        assert new['判断依据或疑点']
    assert Counter(x['复核分流'] for x in rows)==report['结果']
    assert [x for x in rows if x['复核分流']==MORE]==csv_rows(out,'证据不足')
    pairs = list(lines(out,'同源异文对照'))
    assert len(pairs)==report['异文对数']
    for pair in pairs:
        a,b = pair['evidence']
        assert a['unit_id']!=b['unit_id'] and a['file_sha256']!=b['file_sha256']
        for p in [a,b]:
            src = ids[p['unit_id']]
            assert src['复核分流']==MORE and src['来源ID']==pair['source_id']
            assert digest(p['body_text'])==src['原文哈希']==p['body_sha256']
    old = [(x['source_id'],tag(x['label'])) for folder,name in
           [(OUT,'试抽取'),(SECOND,'补充试抽取')] for x in lines(folder,name)]
    assert len(old)==report['前两轮试抽取']
    keys = set(old)
    edits = {x['unit_id']:x for x in lines(out,'修正对照')}
    assert len(edits)==report['正文有变动']
    expected = {k for k,v in ids.items() if v['复核分流']==PASS}
    assert len(expected)+len(old)==report['三轮试抽取合计']
    linked = set()
    with closing(sqlite3.connect((BASE/'corpus.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        for x in lines(out,'补充试抽取'):
            uid,t = x['unit_id'],x['body_text']
            expected.remove(uid)
            key = (x['source_id'],tag(x['label']))
            assert key not in keys and x['review_status']=='pending'
            keys.add(key)
            assert x['source_body_sha256']==ids[uid]['原文哈希']
            assert digest(t)==x['body_sha256'] and norm(t).startswith(norm(x['label']))
            assert x['source_unit_ids'][0]==uid
            for alt in x['source_unit_ids'][1:]+x['alternate_ids']:
                assert ids[alt]['关联单元ID']==uid and alt not in linked
                linked.add(alt)
            if x['source_body_sha256']!=x['body_sha256']:
                e = edits.pop(uid)
                assert e['proposed']==t and digest(e['original'])==x['source_body_sha256']
                assert e['original']==db.execute('SELECT body_text FROM units WHERE unit_id=?',(uid,)).fetchone()[0]
            if x['page_start']:
                assert x['page_start']<=x['page_end']<=int(ids[x['source_unit_ids'][-1]]['PDF止页'])
            if uid.endswith('5ce5140fa23a:U00730'):
                assert x['page_end']==221 and '附件１定义' not in t
            if uid.endswith('8524446b6601:U00012'):
                assert all(s in t for s in ('4秒','95.5%','11.5%'))
            stop = 0
            for c in x['chunks']:
                a,b,h = [c[k] for k in ('evidence_start','evidence_end','context_end')]
                assert 0<=h<=a and stop<=a<b<=len(t) and not t[max(h,stop):a].strip()
                assert c['search_text']==(t[:h]+'\n' if h else '')+t[a:b]
                stop = b
            assert stop and not t[stop:].strip()
    assert not edits and not expected
    assert linked=={k for k,x in ids.items() if x['复核分流'] in ('同源另版','引文回接')}
    found = list(lines(out,'圆圈零漏切条文'))
    assert len(found)==report['单列找回条文']==54
    assert [x['ordinal'] for x in found]==[j+i for j in range(100,601,100) for i in range(1,10)]
    with gzip.open(BASE/'blocks'/(found[0]['file_sha256']+'.json.gz'),'rt',encoding='utf8') as f:
        raw=json.load(f)['blocks']
    last = -1
    for x in found:
        t = x['body_text']
        assert x['ordinal']==number(x['label'].replace('○','零')) and x['body_sha256']==digest(t)
        assert norm(t).startswith(x['label']) and (x['source_id'],tag(x['label'])) not in keys
        stop = 0
        for i,a,b in x['spans']:
            assert i>last and stop<=a<b<=len(t) and not t[stop:a].strip()
            assert t[a:b]==clean(raw[i][2]) and x['page_start']<=raw[i][0]<=x['page_end']
            last,stop = i,b
        assert stop==len(t)
    print('Verified',len(ids),'decisions,',len(linked),'links,',len(found),'recovered articles')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=THIRD)
    check(parser.parse_args().out)
