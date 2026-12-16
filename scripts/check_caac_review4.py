"""Fourth-pass acceptance: immutable input, exact coverage and visual provenance."""
from caac_review4 import (BASE, OUT4, PASS, JOIN, ALT, SIDE, BLOCK, old_items, queue,
                          csv_rows, digest, norm, tag, json, Counter, pymupdf)
import hashlib
import sqlite3
import subprocess
import shutil
from contextlib import closing


def items(name):
    with (OUT4/(name+'.jsonl')).open(encoding='utf8') as f:
        yield from map(json.loads,f)


def verify_pages(rows,book):
    originals={}
    for row in rows:
        if not row['证据册起页']:
            continue
        a,b,p,q=[int(row[x]) for x in ('证据册起页','证据册止页','摘录原件起页','摘录原件止页')]
        assert b-a==q-p and 1<=a<=b<=len(book)
        for j in range(a,b+1):
            ref=(row['文件哈希'],p+j-a)
            assert originals.setdefault(j,ref)==ref
    assert set(originals)==set(range(1,len(book)+1))
    assert sum(level==2 for level,_,_ in book.get_toc())==sum(bool(x['证据册起页']) for x in rows)
    with closing(sqlite3.connect((BASE/'corpus.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        paths=dict(db.execute('SELECT DISTINCT file_sha256,path FROM evidence'))
    # Poppler renders the old indexed-colour meteorological tables consistently.
    renderer=shutil.which('pdftoppm')
    def pixels(page):
        n=str(page.number+1)
        result=subprocess.run([renderer,'-singlefile','-hide-annotations','-f',n,'-l',n,
                               '-scale-to','1000',page.parent.name],capture_output=True,check=True)
        assert result.stdout.startswith(b'P6') and len(result.stdout)>10000
        return result.stdout
    def page_data(page):
        return (page.rect,page.read_contents(),
                [(img[2:8],hashlib.sha256(page.parent.xref_stream(img[0])).digest())
                 for img in page.get_images() if img[0]])
    for sha in sorted(set(x[0] for x in originals.values())):
        path=BASE/paths[sha]
        assert hashlib.sha256(path.read_bytes()).hexdigest()==sha
        with pymupdf.open(path) as original:
            for page,(h,p) in originals.items():
                if h==sha:
                    a,b=original[p-1],book[page-1]
                    assert page_data(a)==page_data(b),(page,p,sha)
                    if renderer:
                        assert pixels(a)==pixels(b),(page,p,sha)
    print('Checked page content and images. Poppler pixel comparison:',bool(renderer))


def check():
    if not __debug__:
        raise RuntimeError('Checks require assertions')
    stats=json.loads((OUT4/'复核报告.json').read_bytes())
    rows=csv_rows(OUT4,'逐条复核')
    ids={x['单元ID']:x for x in rows}
    assert len(ids)==len(rows)==stats['输入行数']==562
    for x,y in zip(rows,queue(),strict=True):
        assert all(x[k]==y[k] for k in ('单元ID','来源ID','文件哈希','原文哈希','原件链接','条号'))
        assert x['判断依据']
    assert stats['复核结果']==Counter(x['第四轮结论'] for x in rows)
    for name,status in [('暂缓抽取',BLOCK),('结构证据',SIDE)]:
        assert csv_rows(OUT4,name)==[x for x in rows if x['第四轮结论']==status]
    edits={x['unit_id']:x for x in items('修正对照')}
    assert len(edits)==stats['正文变动']
    for x in items('原件分流证据'):
        r=ids[x['unit_id']]
        assert r['第四轮结论']!=PASS and digest(x['body_text'])==r['原文哈希']
    repl={x['原单元ID']:x['回接目标ID'] for x in csv_rows(OUT4,'旧集替换清单')}
    assert len(repl)==stats['回接旧集条数']==3
    prior={x['unit_id']:digest(json.dumps(x,ensure_ascii=False)) for x in old_items()}
    assert len(prior)==stats['旧试抽取'] and set(repl)<=prior.keys() and not set(ids)&prior.keys()
    expected={k:v for k,v in prior.items() if k not in repl}
    linked=set()
    for x in items('补充试抽取'):
        uid,t=x['unit_id'],x['body_text']
        assert uid not in expected and ids[uid]['第四轮结论']==PASS
        assert ids[uid]['原文哈希']==x['source_body_sha256'] and digest(t)==x['body_sha256']
        assert norm(t).startswith(norm(x['label'])) and x['review_status']=='pending'
        if x['body_sha256']!=x['source_body_sha256']:
            e=edits.pop(uid)
            assert digest(e['body_text'])==x['source_body_sha256'] and e['proposed']==t
        for other in x['source_unit_ids'][1:]+x['alternate_ids']:
            assert other not in linked
            assert (repl[other] if other in repl else ids[other]['关联单元ID'])==uid
            linked.add(other)
        stop=0
        for c in x['chunks']:
            a,b,h=[c[k] for k in ('evidence_start','evidence_end','context_end')]
            assert 0<=h<=a and stop<=a<b<=len(t) and not t[max(stop,h):a].strip()
            assert c['search_text']==(t[:h]+'\n' if h else '')+t[a:b]
            stop=b
        assert stop and not t[stop:].strip()
        expected[uid]=digest(json.dumps(x,ensure_ascii=False))
    assert not edits
    assert linked==set(repl)|{k for k,v in ids.items() if v['第四轮结论'] in (ALT,JOIN)}
    assert len(expected)==stats['合并试抽取']==len(prior)-len(repl)+stats['复核结果'][PASS]
    keys=set()
    for x in items('合并试抽取'):
        assert expected.pop(x['unit_id'])==digest(json.dumps(x,ensure_ascii=False))
        key=x['source_id'],tag(x['label'])
        assert key not in keys,key
        keys.add(key)
    assert not expected
    recovered=list(items('单列找回条文'))
    assert len({x['candidate_id'] for x in recovered})==len(recovered)==stats['单列找回']
    for x in recovered:
        assert digest(x['body_text'])==x['body_sha256'] and (x['source_id'],tag(x['label'])) not in keys
    with pymupdf.open(OUT4/'原页证据册.pdf') as book:
        assert len(book)==stats['证据册页数']
        verify_pages(rows,book)
    print('Verified',len(rows),'decisions,',len(keys),'articles,',len(linked),'links,',len(recovered),'recovered,',stats['证据册页数'],'pages')
    for f in sorted(OUT4.iterdir()):
        print(hashlib.sha256(f.read_bytes()).hexdigest(),f.name)


if __name__=='__main__':
    check()
