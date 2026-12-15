"""Assemble all 2,890 sources into JSONL, review CSVs and a read-only queryable SQLite snapshot."""
import collections,csv,hashlib,json,re,sqlite3,zipfile
from contextlib import ExitStack
from pathlib import Path
from caac_collect import BASE, ROOT, DATE, ARCH, rows, move
from caac_prepare import STAGE,parts,fingerprint,js
from caac_segment import chunks,digest
COL={'FLFG':'法律法规','MHGZ':'民航规章','GFXWJ':'规范性文件','BZGF':'标准规范'}
def excel(vals):
    return [("'"+v if isinstance(v,str) and v.startswith(('=', '+','-', '@','\t','\r')) else v) for v in vals]
def describe(row,d,docs):
    reasons=[]
    if d['page'].get('error'):reasons.append('发布页失败')
    if any(x.get('error') for x in d.get('attachments',[])):reasons.append('缺附件')
    if any(x.get('error') for x in docs): reasons.append('格式或压缩包成员待处理')
    if any(x.get('sparse') for x in docs):reasons.append('低文本量页')
    if any(x.get('garbled') or 'font_check' in x['flags'] for x in docs):reasons.append('字体或乱码待查')
    if any('repeated_article' in x['flags'] for x in docs):reasons.append('条号重复')
    if any('table' in x['flags'] for x in docs):reasons.append('表格待核')
    if any(x['pages'] and len(x['sparse'])>=x['pages']*.7 and x['engine'] in ('pymupdf','pdf-pages') for x in docs):
        reasons.append('疑似扫描件')
    if any(x['artifact_no'] and x['units']==0 and not x.get('error') for x in docs):reasons.append('空文本附件')
    substantive=[v for v in docs if v['units'] and v.get('role')!='landing' and
                 (v['articles'] or v['sections'] or v['chars']>=180)]
    short=any(v['units'] for v in docs)
    if not substantive:
        reasons.append('仅短文或发布说明' if short else '未提取可用文本')
    return reasons,bool(substantive)
def build():
    entries=rows()
    metrics=collections.defaultdict(collections.Counter)
    warnings=collections.Counter(); types=collections.Counter(); engines=collections.Counter()
    seen=set(); known={}; original_files={}; issues=[]
    sample=ROOT/'docs/思路总结/数据集/附件/04-条款与表格样例.zip'
    with zipfile.ZipFile(sample) as z:
        gold=[json.loads(v) for v in z.read('clauses.jsonl').splitlines()]
        for g in gold:
            known[(g['source_locator']['sha256'],re.match('第.+?条',g['body_text'])[0])]=g
        (BASE/'sample-table.json').write_bytes(z.read('attachment-6.json'))
    with zipfile.ZipFile(ARCH) as z:
        for k in z.namelist():
            if k.endswith('catalog.graphml'):(BASE/'catalog.graphml').write_bytes(z.read(k))
    checks={}
    temp=BASE/'corpus.new'
    temp.unlink(missing_ok=True)
    db=sqlite3.connect(temp)
    db.executescript("""
    PRAGMA journal_mode=OFF;
    PRAGMA synchronous=OFF;
    PRAGMA temp_store=FILE;
    PRAGMA cache_size=-32000;
    CREATE TABLE sources(source_id TEXT PRIMARY KEY, title TEXT, section TEXT, catalog_code TEXT,
      catalog_status TEXT, listed_date TEXT, office TEXT, publication_url TEXT, flags TEXT);
    CREATE TABLE files(source_id TEXT, artifact_no INTEGER, path TEXT, url TEXT, sha256 TEXT, kind TEXT,
      bytes INTEGER, error TEXT,PRIMARY KEY(source_id,artifact_no));
    CREATE TABLE documents(doc_version_id TEXT PRIMARY KEY,source_id TEXT,artifact_no INTEGER,engine TEXT,
      member TEXT,sha256 TEXT,flags TEXT);
    CREATE TABLE units(unit_id TEXT PRIMARY KEY,doc_version_id TEXT,source_id TEXT,kind TEXT,label TEXT,
      heading_path TEXT,body_text TEXT,page_start INTEGER,page_end INTEGER,spans TEXT,body_sha256 TEXT,review_status TEXT);
    CREATE TABLE chunks(chunk_id TEXT PRIMARY KEY,parent_id TEXT,context_end INTEGER,evidence_start INTEGER,
      evidence_end INTEGER,search_text TEXT);
    CREATE VIEW evidence AS SELECT u.*,s.title,s.section,s.catalog_status,s.catalog_code,s.listed_date,
      s.flags,s.publication_url,f.path,f.url,f.sha256 AS file_sha256,d.member,d.engine
      FROM units u JOIN sources s USING(source_id) JOIN documents d ON u.doc_version_id=d.doc_version_id
      JOIN files f ON f.source_id=s.source_id AND f.artifact_no=d.artifact_no;
    """)
    with ExitStack() as stack:
        def file(name,enc='utf8'):
            return stack.enter_context((BASE/name).open('w',encoding=enc,newline=''))
        mf=file('manifest.jsonl'); units=file('units.jsonl'); chunkout=file('chunks.jsonl')
        cat=csv.writer(file('目录.csv','utf-8-sig'));todo=csv.writer(file('复核清单.csv','utf-8-sig'))
        fail=csv.writer(file('缺件.csv','utf-8-sig')); todo.writerow(['来源ID','栏目','目录状态','标题','问题','页面或文件','位置或错误','发布页'])
        cat.writerow(['来源ID','栏目','标题','文号','目录状态','登记日期','发布页','附件链接数','取得附件数','候选条','编号节段','全部单元','检索片段','需核对','本地目录'])
        fail.writerow(['来源ID','标题','目录状态','文件链接','失败原因','发布页'])
        for i,row in enumerate(entries,1):
            sid=row['source_id'];col=row['column'];title=row['title'];status=row['catalog_status']
            state=BASE/'crawl'/(sid+'.json')
            d=json.loads(state.read_bytes())
            meta=json.loads((STAGE/(sid+'.json')).read_bytes())
            if meta['fingerprint']!=fingerprint(d):raise ValueError('rerun caac_prepare.py '+sid)
            docs=meta['documents']; artifacts=list(parts(d))
            reasons,hastext=describe(row,d,docs)
            warnings.update(reasons)
            msg='、'.join(reasons)
            bits=dict(sources=1,catalog_effective=int(status=='有效'),pages=int('file' in d['page']),
                      links=len(artifacts)-1,attachments=sum('file' in x for x in artifacts[1:]),
                      text_sources=int(hastext),any_text=int(any(v['units'] for v in docs)),
                      sources_with_article=int(any(v['articles'] for v in docs)),flagged=int(bool(msg)),
                      pdf_pages=sum(v['pages'] or 0 for v in docs if v['engine'] in ('pymupdf','pdf-pages')),
                      sparse_pages=sum(len(v['sparse']) for v in docs),bad_pages=sum(len(v['garbled']) for v in docs),
                      bytes=sum(v.get('size',0) for v in artifacts),**{k:sum(x[k] for x in docs) for k in ['units','articles','sections','chars','chunks']})
            for key in ('total',col):metrics[key].update(bits)
            mf.write(js({**row,**d,'documents':docs,'issues':reasons,'review_status':'pending'})+'\n')
            db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?,?,?,?)',(sid,title,col,row['catalog_code'],status,row['listed_date'],row['office'],row['publication_url'],msg))
            cat.writerow(excel([sid,COL[col],title,row['catalog_code'],status,row['listed_date'],row['publication_url'],
                     bits['links'],bits['attachments'],bits['articles'],bits['sections'],bits['units'],bits['chunks'],msg,'raw/'+sid]))
            def add_issue(label,path='',details=''):
                todo.writerow(excel([sid,COL[col],status,title,label,path,details,row['publication_url']]))
            if msg:add_issue(msg)
            for j,m in enumerate(artifacts):
                url=m.get('url',m.get('link'))
                db.execute('INSERT INTO files VALUES(?,?,?,?,?,?,?,?)',(sid,j,m.get('file'),url,m.get('sha256'),m.get('kind'),m.get('size'),m.get('error')))
                if 'file' in m:
                    original_files[m['file']]=m['sha256']
                    seen.add(m['sha256'])
                else:
                    fail.writerow(excel([sid,title,status,url,m.get('error'),row['publication_url']]))
                    issues.append({'source_id':sid,'url':url,'error':m.get('error')})
            for v in docs:
                engines[v['engine']]+=1
                n=v['artifact_no'];path=artifacts[n].get('file','')
                db.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?)',(v['doc_version_id'],sid,n,v['engine'],v['member'],v['sha256'],js(v['flags'])))
                if v['error']:add_issue('解析待处理',path,str(v['member'] or '')+' '+v['error'])
                for k,label in (('sparse','低文本量页'),('garbled','乱码页')):
                    if v[k]:add_issue(label,path,(v['member'] or '')+' '+','.join(map(str,v[k])))
            count=0
            with (STAGE/(sid+'.jsonl')).open(encoding='utf8') as f:
                for line in f:
                    u=json.loads(line)
                    assert u['source_id']==sid and u['body_sha256']==digest(u['body_text'])
                    assert all(0<=a<b<=len(u['body_text']) for _,a,b in u['spans'])
                    units.write(line)
                    types[u['kind']]+=1
                    db.execute('INSERT INTO units VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                               (u['unit_id'],u['doc_version_id'],sid,u['kind'],u['label'],js(u['heading_path']),
                                u['body_text'],u['page_start'],u['page_end'],js(u['spans']),u['body_sha256'],'pending'))
                    key=(u['file_sha256'],u['label'])
                    if key in known:
                        g=known[key]; ref=g['clause_version_id']
                        assert re.sub(r'\s','',u['body_text'])==re.sub(r'\s','',g['body_text']),ref
                        checks[ref]=u['unit_id']
                    for n,ch in enumerate(chunks(u),1):
                        count+=1; uid=u['unit_id'];cid=uid+f':C{n:04d}'
                        chunkout.write(js(dict(parent_id=uid,chunk_id=cid,**ch))+'\n')
                        db.execute('INSERT INTO chunks VALUES(?,?,?,?,?,?)',
                                  (cid,uid,ch['context_end'],ch['evidence_start'],ch['evidence_end'],ch['search_text']))
            assert count==bits['chunks']
            if i%200==0 or i==len(entries):
                db.commit()
                print(i,'sources',sum(types.values()),'units',flush=True)
    assert len(checks)==len(gold)==48
    assert db.execute("select count(*) from chunks where parent_id=?",(checks['FOD-03@2022-18:A14'],)).fetchone()[0]==3
    assert db.execute("select page_start,page_end from units where unit_id=?",(checks['FOD-02@2022-10:A27'],)).fetchone()==(11,12)
    assert db.execute("select page_start,page_end from units where unit_id=?",(checks['FOD-01@2025-5:A76'],)).fetchone()==(28,28)
    db.executescript("""
        CREATE INDEX unit_source ON units(source_id,label);
        CREATE INDEX unit_document ON units(doc_version_id);
        CREATE INDEX chunk_parent ON chunks(parent_id);
        CREATE INDEX source_status ON sources(catalog_status,section);
    """)
    db.commit()
    assert db.execute('SELECT count(*) FROM evidence').fetchone()[0]==metrics['total']['units']
    assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    db.close()
    move(temp,BASE/'corpus.sqlite3')
    (BASE/'originals.sha256').write_text(''.join(f'{v}  {k}\n' for k,v in sorted(original_files.items())),encoding='utf8')
    (BASE/'sample-check.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf8')
    report=dict(snapshot=DATE,counts=metrics,original_files=len(original_files),distinct_originals=len(seen),
                unit_kinds=types,engines=engines,issues_by_source=warnings,missing=issues,
                sample_checks=len(checks),review_status='pending')
    (BASE/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(js(metrics['total']),flush=True)
if __name__=='__main__':build()
