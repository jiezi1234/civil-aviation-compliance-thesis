"""Read original files into locatable blocks. This module never runs Office or extracts archive paths."""
import argparse, collections, gzip, hashlib, io, json, os, re, struct, subprocess, zipfile
from concurrent.futures import ProcessPoolExecutor,as_completed
from pathlib import Path
from caac_collect import BASE, rows, page, move
CACHE=BASE/'blocks'
VERSION='v1'
BSDTAR='tar.exe' if os.name=='nt' else 'bsdtar'
SINGLE_RAR='16e5357646c6875f7e394aa50256a4721c82664c2330fb376974052e75039f40'
PDF_RE=re.compile(r'^[\s—–－-]*[0-9０-９]{1,3}[\s—–－-]*$')
def read_html(m):
    tree=page(m)
    found=tree.xpath('//div[@class="content"]|//*[@id="liAll"]')
    if not found: raise ValueError('unrecognized body container')
    root=found[0]
    for el in root.xpath('.//script|.//style|.//*[@id="id_tblAppendix"]|.//noscript'):
        el.drop_tree()
    out=[]
    buf=[]
    pos=None
    def flush():
        if ''.join(buf).strip(): out.append([1,pos,''.join(buf)])
        buf.clear()
    def walk(el):
        nonlocal pos
        if not isinstance(el.tag,str): return
        boundary=el.tag in ('p','br','div','hr','tr','table','li','h1','h2','h3','h4','h5','h6','center')
        if boundary: flush()
        if not buf or not ''.join(buf).strip(): pos=tree.getroottree().getpath(el)
        if el.text: buf.append(el.text)
        for child in el:
            walk(child)
            if child.tail:
                if not buf: pos=tree.getroottree().getpath(child)+'/following-sibling::text()[1]'
                buf.append(child.tail)
        if el.tag in ('td','th'): buf.append('\t')
        if boundary: flush()
    walk(root)
    flush()
    return dict(engine='lxml',blocks=out,pages=1,tables=len(root.xpath('.//table')))
def read_pdf(data,inventory=False):
    import pymupdf as fitz
    fitz.TOOLS.mupdf_display_errors(False)
    fitz.TOOLS.mupdf_display_warnings(False)
    out=[]; suspect=[]; bad=[]; edge={}; frequencies=collections.Counter()
    with fitz.open(stream=data,filetype='pdf') as doc:
        if doc.needs_pass: raise ValueError('encrypted PDF')
        if inventory or len(doc)>1500:
            for k,p in enumerate(doc,1):
                s=p.get_text('text',flags=3).strip()
                if len(s)<35:suspect.append(k)
                if s:out.append([k,None,s])
            return dict(engine='pdf-pages',blocks=out,pages=len(doc),sparse=suspect,tables=1)
        for k,p in enumerate(doc,1):
            start=len(out)
            h=p.cropbox.height
            for b in p.get_text('dict',flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
                for ln in b.get('lines',[]):
                    text=''.join(s['text'] for s in ln['spans']).strip()
                    if not text: continue
                    box=[round(x,1) for x in ln['bbox']]
                    if box[3]<.115*h or box[1]>.885*h:
                        key=('t' if box[3]<.115*h else 'b',re.sub(r'\s+','',text))
                        edge[len(out)]=key
                        frequencies[key]+=1
                    out.append([k,box,text])
            letters=''.join(x[2] for x in out[start:])
            if len(letters)<35: suspect.append(k)
            if len(re.findall('[\ufffd\ue000-\uf8ff\x00-\x08\x0b\x0e-\x1f]',letters))>max(2,len(letters)*.015): bad.append(k)
        pages=len(doc)
        omit=[i for i,key in edge.items() if (PDF_RE.fullmatch(key[1]) and (key[0]=='b' or '—' in key[1])) or
              (frequencies[key]>=max(3,pages*.4) and len(key[1])<=60 and not key[1].startswith('第'))]
    return dict(engine='pymupdf',blocks=out,pages=pages,omit=omit,sparse=suspect,garbled=bad)
def read_doc(data):
    import olefile
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        w=ole.openstream('WordDocument').read()
        flags=struct.unpack_from('<H',w,10)[0]
        if flags&0x100: raise ValueError('encrypted Word')
        t=ole.openstream('1Table' if flags&0x200 else '0Table').read()
        cpmax=struct.unpack_from('<I',w,76)[0]
        off,size=struct.unpack_from('<II',w,418)
        clx=t[off:off+size]; i=0
        while clx[i]==1: i+=3+struct.unpack_from('<H',clx,i+1)[0]
        if clx[i]!=2: raise ValueError('unknown Word piece table')
        n=(struct.unpack_from('<I',clx,i+1)[0]-4)//12
        if not 0<n<200000: raise ValueError('bad piece count')
        cp=struct.unpack_from(f'<{n+1}I',clx,i+5)
        start=i+5+4*(n+1)
        pieces=[]
        for j in range(n):
            length=min(cpmax,cp[j+1])-cp[j]
            if length<=0: break
            fc=struct.unpack_from('<I',clx,start+8*j+2)[0]
            if fc&0x40000000:
                pos=(fc&0x3fffffff)//2
                pieces.append(w[pos:pos+length].decode('cp1252','replace'))
            else: pieces.append(w[fc:fc+2*length].decode('utf-16-le','replace'))
    txt=''.join(pieces)
    blocks=[[1,i,s] for i,s in enumerate(re.split('[\r\x0b\x0c]',txt),1) if s.strip()]
    return dict(engine='olefile-word97',blocks=blocks,pages=None)
def read_docx(data):
    import docx
    d=docx.Document(io.BytesIO(data)); out=[]; tables=0
    for i,v in enumerate(d.iter_inner_content(),1):
        if hasattr(v,'rows'):
            tables+=1
            for k,row in enumerate(v.rows,1):
                out.append([1,[i,k],'\t'.join(c.text for c in row.cells)])
        elif v.text.strip(): out.append([1,i,v.text])
    return dict(engine='python-docx',blocks=out,tables=tables,pages=None)
def read_excel(data,ext):
    out=[]
    if ext=='xls':
        import xlrd
        wb=xlrd.open_workbook(file_contents=data)
        sheets=((s.name,(s.row_values(i) for i in range(s.nrows))) for s in wb.sheets())
    else:
        import openpyxl
        wb=openpyxl.load_workbook(io.BytesIO(data),read_only=True,data_only=True,keep_links=False)
        sheets=((s.title,s.values) for s in wb)
    for name,sheet in sheets:
        for i,line in enumerate(sheet,1):
            s='\t'.join('' if v is None else str(v) for v in line)
            if s.strip():out.append([1,[name,i],s])
    return dict(engine=ext,blocks=out,pages=None,tables=1)

def cachefile(m):
    return CACHE/(m['sha256']+'.json.gz')
def load(m):
    with gzip.open(cachefile(m),'rt',encoding='utf8') as f: return json.load(f)
def save(m,d):
    path=cachefile(m)
    temp=path.with_suffix('.tmp')
    with gzip.open(temp,'wt',encoding='utf8',compresslevel=3) as fp:
        json.dump(d,fp,ensure_ascii=False,separators=(',',':'))
    move(temp,path)
def extract(data,kind):
    if data[:1024].find(b'%PDF-')!=-1: return read_pdf(data)
    if kind in ('zip','docx','xlsx','doc','xls','wps') and data.startswith(b'PK'):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info=z.infolist()
            if len(info)>3000 or sum(i.file_size for i in info)>350*1024**2:
                raise ValueError('archive size limit')
            if 'word/document.xml' in z.namelist(): return read_docx(data)
            if 'xl/workbook.xml' in z.namelist(): return read_excel(data,'xlsx')
            members=[]
            for i in info:
                if i.is_dir():continue
                name=i.filename
                if not i.flag_bits&0x800:
                    try:name=name.encode('cp437').decode('gb18030')
                    except UnicodeError:pass
                ext=Path(name).suffix.lower().lstrip('.')
                m=dict(member=name,size=i.file_size,kind=ext)
                members.append(m)
                if ext not in ('pdf','docx','doc','xls','xlsx','wps','txt') or i.file_size>120*1024**2:
                    m['error']='unsupported archive member'
                    continue
                try:
                    blob=z.read(i)
                    m['sha256']=hashlib.sha256(blob).hexdigest()
                    if ext in ('docx','xlsx','doc','wps','xls') and blob.startswith(b'PK'):
                        with zipfile.ZipFile(io.BytesIO(blob)) as inner:
                            if not {'word/document.xml','xl/workbook.xml'}.intersection(inner.namelist()): raise ValueError('nested archive')
                    m.update(extract(blob,ext))
                except Exception as e: m['error']=repr(e)[:200]
            return dict(engine='zip',members=members,blocks=[])
    if kind in ('doc','wps','docx') and data.startswith(b'\xd0\xcf'):return read_doc(data)
    if kind=='xls':return read_excel(data,'xls')
    if kind in ('txt','csv'):
        try: raw=data.decode('utf-8-sig')
        except UnicodeError: raw=data.decode('gb18030','replace')
        return dict(engine='plain',blocks=[[1,i,s] for i,s in enumerate(raw.splitlines(),1) if s.strip()])
    raise ValueError('unsupported format or invalid signature '+kind+' '+data[:8].hex())
def parse(m):
    try:
        if m['kind']=='html': d=read_html(m)
        elif m['kind']=='rar':
            path=BASE/m['file']
            listing=subprocess.check_output([BSDTAR,'-tf',str(path)],timeout=30)
            names=listing.decode('gb18030' if os.name=='nt' else 'utf8','replace').splitlines()
            names=[name for name in names if name]
            if m['sha256']==SINGLE_RAR and len(names)==1 and names[0].lower().endswith('.pdf'):
                # The audited archive contains one PDF. Stream to stdout, never to member-supplied paths.
                with path.open('rb') as handle:
                    if hashlib.file_digest(handle,'sha256').hexdigest()!=SINGLE_RAR:raise ValueError('archive changed')
                blob=subprocess.check_output([BSDTAR,'-xOf',str(path)],timeout=90)
                if len(blob)!=158743316:raise ValueError('unexpected PDF size')
                member=dict(member=names[0],kind='pdf',size=len(blob),sha256=hashlib.sha256(blob).hexdigest(),**read_pdf(blob))
                d=dict(engine='rar',members=[member],blocks=[])
            else:
                d=dict(engine='rar-index',blocks=[],entries=names,error='RAR member texts pending')
        elif m.get('inventory') and m['kind']=='pdf': d=read_pdf((BASE/m['file']).read_bytes(),True)
        else: d=extract((BASE/m['file']).read_bytes(),m['kind'])
    except Exception as e: d=dict(error=repr(e)[:200],blocks=[],engine='failed')
    d['version']=VERSION
    save(m,d)
    return d['engine'],len(d['blocks'])
def collect(column=None):
    for r in rows():
        if column and r['column']!=column: continue
        f=BASE/'crawl'/(r['source_id']+'.json')
        if not f.exists():continue
        d=json.loads(f.read_bytes())
        for m in [d['page'],*d.get('attachments',[])]:
            if m.get('file'):
                m['inventory']='已获批准的民用航空产品和零部件目录' in r['title']
                yield m
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--workers',type=int,default=3)
    ap.add_argument('--refresh',action='store_true')
    ap.add_argument('--column')
    args=ap.parse_args()
    CACHE.mkdir(exist_ok=True,parents=True)
    def needs_parse(m):
        if args.refresh or not cachefile(m).exists():return True
        if m['kind']=='rar':
            with gzip.open(cachefile(m),'rb') as f:return b'"engine":"rar' not in f.read(100)
        if m['inventory'] and m['kind']=='pdf':
            with gzip.open(cachefile(m),'rb') as f:return b'"engine":"pymupdf"' in f.read(100)
        return False
    files={m['sha256']:m for m in collect(args.column) if needs_parse(m)}
    files=dict(sorted(files.items(),key=lambda t:t[1]['inventory']))
    print('new files',len(files),flush=True)
    counts=collections.Counter(); n=0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        jobs={pool.submit(parse,m):m for m in files.values()}
        for i,j in enumerate(as_completed(jobs),1):
            try:
                name,num=j.result()
                counts[name]+=1;n+=num
            except Exception as e:print(jobs[j]['file'],str(e)[:120])
            if i%200==0 or i==len(jobs):print(i,n,counts,flush=True)
