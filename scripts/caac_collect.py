"""Download the frozen CAAC catalog. Resume intact files. Never open embedded objects."""
import argparse, hashlib, json, os, re, time, threading, zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin,urlsplit,unquote
import requests
from lxml import html
ROOT=Path(__file__).resolve().parents[1]
DATE='2026-12-15'
BASE=ROOT/'data'/'caac'/DATE
CAT=BASE/'catalog.jsonl'
ARCH=ROOT/'docs/思路总结/数据集/附件/03-四栏目录与来源图-20261215.zip'
LOCAL=threading.local()
LOCK=threading.Lock()
NEXT=0.
DELAY=.15
EXT={'pdf','doc','docx','xls','xlsx','ppt','pptx','zip','rar','7z','wps','ofd','rtf','txt','et','csv','tif','tiff','jpg','jpeg','png','gif','bmp'}
def move(tmp,path):
    for i in range(6):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if i==5: raise
            time.sleep(.1*(i+1))
def dump(path,data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf8')
    move(tmp,path)
def rows():
    BASE.mkdir(parents=True,exist_ok=True)
    if not CAT.exists():
        with zipfile.ZipFile(ARCH) as z:
            CAT.write_bytes(z.read(next(k for k in z.namelist() if k.endswith('catalog.jsonl'))))
    entries=[json.loads(l) for l in CAT.read_text(encoding='utf8').splitlines()]
    assert len(set(x['source_id'] for x in entries))==len(entries)==2890
    return entries
def throttle(pause=0):
    global NEXT
    with LOCK:
        NEXT=max(NEXT,time.monotonic()+pause)
        turn=NEXT
        NEXT+=DELAY
    time.sleep(max(0,turn-time.monotonic()))
def check(url):
    u=urlsplit(url)
    if u.scheme!='https' or u.netloc.lower()!='www.caac.gov.cn' or not u.path.startswith(('/XXGK/','/PHONE/','/big5/')):
        raise ValueError('external or non-catalog URL')
def fetch(url,path,kind,referer):
    if not hasattr(LOCAL,'s'):
        LOCAL.s=requests.Session()
        LOCAL.s.headers['User-Agent']='Mozilla/5.0 (compatible; UniversityAcademicCorpus/1.0)'
    part=path.with_suffix('.part')
    try:
        for hop in range(4):
            check(url)
            throttle()
            with LOCAL.s.get(url,headers={'Referer':referer},timeout=(6,20),stream=True,allow_redirects=False) as r:
                if r.is_redirect:
                    url=urljoin(url,r.headers['Location'])
                    continue
                if r.status_code in (429,503):
                    wait=r.headers.get('Retry-After','')
                    throttle(min(180,max(15,int(wait))) if wait.isdigit() else 20)
                r.raise_for_status()
                digest=hashlib.sha256()
                with part.open('wb') as f:
                    for chunk in r.iter_content(131072):
                        f.write(chunk)
                        digest.update(chunk)
                        if f.tell()>350*1024*1024: raise ValueError('size limit')
                with part.open('rb') as f: head=f.read(32768).lower()
                if kind=='html':
                    if b'<title' not in head or b'404 not found' in head or part.stat().st_size<1500: raise ValueError('invalid HTML')
                elif len(head)<30 or b'<html' in head[:200] or (kind=='pdf' and b'%pdf-' not in head[:1024]):
                    raise ValueError('invalid attachment, bytes='+str(part.stat().st_size))
                move(part,path)
                return dict(file=path.relative_to(BASE).as_posix(),sha256=digest.hexdigest(),size=path.stat().st_size,
                            retrieved_at=datetime.now().astimezone().isoformat(timespec='seconds'),url=url,kind=kind)
        raise ValueError('redirect limit')
    finally: part.unlink(missing_ok=True)
def valid(d):
    if not d or not d.get('file'): return False
    p=BASE/d['file']
    if not p.is_file() or p.stat().st_size!=d['size']: return False
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()==d['sha256']
def page(d):
    data=(BASE/d['file']).read_bytes()
    try: return html.fromstring(data.decode('utf-8-sig'))
    except UnicodeDecodeError: return html.fromstring(data.decode('gb18030','replace'))
def links(doc,url):
    seen=set()
    for a in doc.xpath('//a[@href]|//*[@id="liAll"]//img[@src]|//div[@class="content"]//img[@src]'):
        raw=(a.get('href') or a.get('src') or '').strip()
        if not raw or raw.startswith(('javascript:','#','data:')): continue
        dest=urljoin(url,raw).split('#')[0].replace('http://www.caac.gov.cn/','https://www.caac.gov.cn/')
        name=unquote(urlsplit(dest).path).rsplit('/',1)[-1]
        ext=name.split('.')[-1].lower()
        if ext not in EXT or dest in seen: continue
        if ext in {'png','jpg','jpeg','bmp','gif'} and not re.match('[PW][0-9]',name,re.I): continue
        seen.add(dest)
        yield dict(link=dest,kind=ext,label=' '.join(a.text_content().split())[:500])
def job(r):
    sid=r['source_id']
    folder=BASE/'raw'/sid
    folder.mkdir(parents=True,exist_ok=True)
    state=BASE/'crawl'/(sid+'.json')
    d=json.loads(state.read_text(encoding='utf8')) if state.exists() else dict(source_id=sid)
    if not valid(d.get('page')):
        url=r['publication_url']
        for u in dict.fromkeys([url,url.replace('/XXGK/XXGK/','/PHONE/XXGK_17/XXGK/')]):
            try:
                d['page']=fetch(u,folder/'publication.html','html',r['catalog_url'])
                break
            except Exception as e:
                d['page']=dict(url=u,error=str(e)[:350])
        dump(state,d)
        if 'error' in d['page']: return 1,0,0
    doc=page(d['page'])
    d['page_title']=(doc.findtext('.//title') or '').strip()
    old={v['link']:v for v in d.get('attachments',[])}
    d['attachments']=list(links(doc,d['page']['url']))
    d['attachments'].sort(key=lambda item:item['kind'] in ('bmp','gif'))
    for i,m in enumerate(d['attachments'],1):
        if valid(old.get(m['link'])):
            m.update(old[m['link']])
            continue
        try: m.update(fetch(m['link'],folder/f"{i:03d}.{m['kind']}",m['kind'],d['page']['url']))
        except Exception as e:
            alt=m['link'].replace('/PHONE/XXGK_17/XXGK/','/XXGK/XXGK/') if '/PHONE/' in m['link'] else m['link'].replace('/XXGK/XXGK/','/PHONE/XXGK_17/XXGK/')
            try:
                if alt==m['link']: raise e
                m.update(fetch(alt,folder/f"{i:03d}.{m['kind']}",m['kind'],d['page']['url']))
            except Exception as last: m['error']=str(last)[:350]
    dump(state,d)
    return 0,len(d['attachments']),sum('error' in x for x in d['attachments'])
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--workers',type=int,default=12)
    ap.add_argument('--delay',type=float,default=.15)
    ap.add_argument('--limit',type=int,default=0)
    ap.add_argument('--retry-only',action='store_true')
    ap.add_argument('--source',nargs='+')
    args=ap.parse_args()
    DELAY=max(.1,args.delay)
    data=rows()
    if args.source:data=[r for r in data if r['source_id'] in args.source]
    if args.retry_only:
        def incomplete(r):
            f=BASE/'crawl'/(r['source_id']+'.json')
            if not f.is_file():return True
            d=json.loads(f.read_bytes())
            return 'attachments' not in d or any('error' in v for v in [d['page'],*d.get('attachments',[])])
        data=[r for r in data if incomplete(r)]
    (BASE/'crawl').mkdir(exist_ok=True)
    if args.limit: data=data[:args.limit]
    t=time.monotonic()
    a=b=c=0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures={ex.submit(job,r):r['source_id'] for r in data}
        for n,f in enumerate(as_completed(futures),1):
            try:
                x,y,z=f.result()
                a+=x;b+=y;c+=z
            except Exception as e:
                print(futures[f],repr(e),flush=True)
                a+=1
            if n%50==0 or n==len(data) or n==5: print(n,round(time.monotonic()-t),'seconds','page errors',a,'links',b,'attachment errors',c,flush=True)
