"""Build resumable, source-specific shards. Use --refresh after changing parsing rules."""
import json, argparse, collections, re, hashlib, sys
from concurrent.futures import ProcessPoolExecutor
from caac_extract import BASE, rows, cachefile, load, move
from caac_segment import split, chunks, AP_SHA, digest
STAGE=BASE.parents[2]/'.dev'/'caac-units'/BASE.name
def js(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def parts(d):
    yield d['page']
    yield from d.get('attachments',[])
def fingerprint(d):
    return digest(js([m.get('sha256',m.get('error')) for m in parts(d)])+
                  ('rar-v2' if any(m.get('kind')=='rar' for m in parts(d)) else ''))
def prepare(d):
    sid=d['source_id']
    out=STAGE/(sid+'.jsonl')
    tmp=out.with_suffix('.tmp')
    docs=[]
    with tmp.open('w',encoding='utf8',newline='\n') as fp:
        for a,m in enumerate(parts(d)):
            if not m.get('file'):continue
            data=load(m)
            for k,v in enumerate(data.get('members',[data]),1):
                sub=v.get('member')
                sha=v.get('sha256',m['sha256'])
                vid=sid+f':F{a:03d}'+(f':M{k:04d}' if sub else '')+':'+sha[:12]
                engine=v.get('engine','failed')
                stats=dict(doc_version_id=vid,artifact_no=a,engine=engine,member=sub,
                           sha256=sha,pages=v.get('pages'),blocks=len(v.get('blocks',[])),
                           sparse=v.get('sparse',[]),garbled=v.get('garbled',[]),tables=v.get('tables',0),
                           error=v.get('error'),units=0,chars=0,articles=0,sections=0,chunks=0,flags=[])
                docs.append(stats)
                if v.get('error'):continue
                article_labels=set()
                if len(v.get('sparse',[]))>0:stats['flags'].append('sparse')
                if v.get('garbled'):stats['flags'].append('garbled')
                if v.get('tables'):stats['flags'].append('table')
                if sha==AP_SHA:stats['flags'].append('AP_p11_12_corrected')
                if engine=='pymupdf' and sum(t.count('９') for _,_,t in v['blocks'])>5:
                    stats['flags'].append('font_check')
                for n,u in enumerate(split(v,sha),1):
                    kind=u['kind']
                    if kind=='article':
                        stats['articles']+=1
                        if u['label'] in article_labels and 'repeated_article' not in stats['flags']:
                            stats['flags'].append('repeated_article')
                        article_labels.add(u['label'])
                    elif kind=='section':stats['sections']+=1
                    stats['chars']+=len(u['body_text']);stats['units']+=1
                    u.update(unit_id=vid+f':U{n:05d}',doc_version_id=vid,source_id=sid,
                             file_sha256=m['sha256'],member_index=k if sub else None,review_status='pending')
                    if (kind=='passage' and engine=='lxml' and not stats['articles'] and
                            ('现予公布' in u['body_text'] or '修改为' in u['body_text'])):u['kind']='notice'
                    if kind=='passage' and '目录' in u['body_text'][:15].replace(' ',''):u['kind']='contents_candidate'
                    stats['chunks']+=sum(1 for _ in chunks(u))
                    fp.write(js(u)+'\n')
                if stats['articles'] and engine=='lxml':stats['role']='article_text'
                elif engine=='lxml' and d.get('attachments') and stats['chars']<600:stats['role']='landing'
                else:stats['role']='text' if stats['chars'] else 'empty'
    move(tmp,out)
    meta=out.with_suffix('.json')
    temp=meta.with_suffix('.tmp')
    temp.write_text(js(dict(fingerprint=fingerprint(d),documents=docs)),encoding='utf8')
    move(temp,meta)
    return sum(v['units'] for v in docs)
def batch(refresh,skip_inventories=False):
    for r in rows():
        if skip_inventories and '已获批准的民用航空产品和零部件目录' in r['title']:continue
        sid=r['source_id']
        state=BASE/'crawl'/(sid+'.json')
        meta=STAGE/(sid+'.json')
        if not state.is_file():continue
        d=json.loads(state.read_bytes())
        if not refresh and meta.exists() and json.loads(meta.read_bytes())['fingerprint']==fingerprint(d):continue
        if all(cachefile(m).exists() for m in parts(d) if m.get('file')):yield d
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--refresh',action='store_true')
    ap.add_argument('--skip-inventories',action='store_true')
    ap.add_argument('--workers',type=int,default=2)
    args=ap.parse_args()
    STAGE.mkdir(parents=True,exist_ok=True)
    work=list(batch(args.refresh,args.skip_inventories))
    print('new sources',len(work),flush=True)
    count=0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i,n in enumerate(pool.map(prepare,work),1):
            count+=n
            if i%100==0 or i==len(work):print(i,count,'units',flush=True)
