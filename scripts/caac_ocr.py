"""Optional Windows or Tesseract OCR. Machine readings remain separate from ordinary clauses."""
import argparse,json,subprocess,tempfile,time,sqlite3,csv,os,io
from pathlib import Path
import pymupdf
from caac_collect import BASE,move,ROOT
from caac_segment import clean
from caac_prepare import js
OUT=BASE/'ocr'
def recognize_page(png, windows_process=None):
    if windows_process is not None:
        windows_process.stdin.write(str(png)+'\n')
        windows_process.stdin.flush()
        result=json.loads(windows_process.stdout.readline())
        if result.get('error'):raise RuntimeError(result['error'])
        result['engine']='Windows.Media.Ocr'
        return result
    # Group word boxes in reading order, retaining the first word's pixel position.
    result=subprocess.run(
        ['tesseract',str(png),'stdout','-l','chi_sim+eng','tsv'],
        capture_output=True,encoding='utf8',timeout=120,check=True,
        env={**os.environ,'OMP_THREAD_LIMIT':'1'})
    lines={}
    for row in csv.DictReader(io.StringIO(result.stdout),delimiter='\t',quoting=csv.QUOTE_NONE):
        if row['level']!='5' or not (row.get('text') or '').strip():continue
        key=(row['block_num'],row['par_num'],row['line_num'])
        line=lines.setdefault(key,dict(x=int(row['left']),y=int(row['top']),text=''))
        line['text']=(line['text']+' '+row['text']).strip()
    return dict(engine='Tesseract',language='chi_sim+eng',lines=list(lines.values()))

def todo():
    for line in (BASE/'manifest.jsonl').open(encoding='utf8'):
        row=json.loads(line)
        if any(d['units'] for d in row['documents']): continue
        for d in row['documents']:
            if d['engine']!='pymupdf' or d['member']:continue
            m=row['attachments'][d['artifact_no']-1]
            yield row,d,m
def run(args):
    OUT.mkdir(exist_ok=True)
    jobs=sorted(todo(),key=lambda x:(x[0]['catalog_status']!='有效',x[0]['column'] not in ['FLFG','MHGZ'],x[1]['pages']))
    script=Path(__file__).with_suffix('.ps1')
    p=None
    if os.name=='nt':
        p=subprocess.Popen(['powershell.exe','-NoProfile','-NonInteractive','-File',str(script)],stdin=subprocess.PIPE,
                      stdout=subprocess.PIPE,text=True,encoding='utf8',creationflags=subprocess.CREATE_NO_WINDOW)
    t=time.monotonic()
    total=0
    try:
        with tempfile.TemporaryDirectory(dir=ROOT/'.dev') as stage:
            png=Path(stage)/'page.png'
            for r,d,m in jobs:
                if not args.all and (r['column'] not in ['FLFG','MHGZ'] or r['catalog_status']!='有效'):continue
                if args.limit and d['pages']>args.limit:continue
                if args.effective and r['catalog_status']!='有效':continue
                dest=OUT/m['sha256']
                dest.mkdir(exist_ok=True)
                with pymupdf.open(BASE/m['file']) as doc:
                    for n,page in enumerate(doc,1):
                        if args.preview and d['pages']>3 and n>1:break
                        path=dest/f'{n:05d}.json'
                        if path.exists():continue
                        scale=min(2.5,1600/max(page.rect.width,page.rect.height))
                        image=page.get_pixmap(matrix=pymupdf.Matrix(scale,scale),colorspace=pymupdf.csGRAY)
                        image.save(png)
                        result=recognize_page(png,p)
                        result.update(file_sha256=m['sha256'],page=n,scale=scale,review_status='pending')
                        tmp=path.with_suffix('.tmp');tmp.write_text(js(result),encoding='utf8');move(tmp,path)
                        total+=1
                        if total==1 or total%10==0:print(total,round(time.monotonic()-t,2),r['source_id'],n,len(result['lines']),flush=True)
                print('read',r['source_id'],len(list(dest.glob('*.json'))),'of',d['pages'],flush=True)
    finally:
        if p is not None:
            p.stdin.close()
            p.wait()
def index():
    (ROOT/'.dev').mkdir(exist_ok=True)
    db=sqlite3.connect(BASE/'corpus.sqlite3')
    db.execute('BEGIN')
    db.execute('DROP TABLE IF EXISTS ocr_pages')
    db.execute('CREATE TABLE ocr_pages(source_id TEXT,doc_version_id TEXT,sha256 TEXT,page INTEGER,body_text TEXT,review_status TEXT,PRIMARY KEY(doc_version_id,page))')
    counts={}
    with (BASE/'ocr-pages.jsonl').open('w',encoding='utf8') as out:
        for r,d,m in todo():
            progress=counts.setdefault(r['source_id'],[0,0,0])
            progress[1]+=d['pages']
            for f in sorted((OUT/m['sha256']).glob('*.json')):
                a=json.loads(f.read_bytes())
                assert a['file_sha256']==m['sha256'] and 1<=a['page']<=d['pages']
                text='\n'.join(clean(l['text']) for l in a['lines'])
                progress[0]+=1
                progress[2]+=int(bool(text.strip()))
                doc=dict(source_id=r['source_id'],doc_version_id=d['doc_version_id'],sha256=m['sha256'],page=a['page'],body_text=text,review_status='pending')
                db.execute('INSERT INTO ocr_pages VALUES(?,?,?,?,?,?)',tuple(doc.values()))
                out.write(js(doc)+'\n')
    db.commit()
    with (BASE/'待补正文.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['来源ID','标题','目录状态','栏目','处理情况','识别页数','文件总页数','识别非空页数','发布页'])
        for line in (BASE/'manifest.jsonl').open(encoding='utf8'):
            r=json.loads(line)
            if any(d['units'] for d in r['documents']):continue
            done,total,nonempty=counts.get(r['source_id'],[0,0,0])
            status=('无附件且正文为空' if not r['attachments'] else
                    '等待读取' if not done else 'OCR 全页待核' if done==total else 'OCR 部分页待补')
            writer.writerow([r['source_id'],r['title'],r['catalog_status'],r['column'],status,done,total,nonempty,r['publication_url']])
    print(db.execute('SELECT COUNT(DISTINCT source_id),COUNT(*),SUM(length(body_text)) FROM ocr_pages').fetchone())
    db.close()
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--all',action='store_true')
    ap.add_argument('--effective',action='store_true')
    ap.add_argument('--index-only',action='store_true')
    ap.add_argument('--limit',type=int)
    ap.add_argument('--preview',action='store_true',help='Read all pages for short PDFs, otherwise only the first page')
    ap.add_argument('--cache-only',action='store_true')
    args=ap.parse_args()
    if not args.index_only:run(args)
    if not args.cache_only:index()
