"""Export an Excel-readable article view and a portable, source-linked local search package."""
import json,sqlite3,zipfile,csv,collections,hashlib,shutil
from caac_collect import BASE,ROOT,DATE,move
from caac_build import excel
from caac_ocr import index
def release():
    index()
    db=sqlite3.connect((BASE/'corpus.sqlite3').as_uri()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    report=json.loads((BASE/'report.json').read_bytes())
    audit=json.loads((BASE/'link-audit.json').read_bytes())
    assert not audit['corrupt'] and not audit['unmapped'] and audit['sha256_pass']==report['original_files']
    counts=report['counts']['total']
    assert db.execute('select count(*) from chunks').fetchone()[0]==counts['chunks']
    assert db.execute('select count(*) from chunks c left join units u on c.parent_id=u.unit_id where u.unit_id is null').fetchone()[0]==0
    assert db.execute('select count(*) from evidence where url is null or file_sha256 is null').fetchone()[0]==0
    with (BASE/'条款.csv').open('w',encoding='utf-8-sig',newline='') as f:
        out=csv.writer(f)
        out.writerow(['栏目','标题','文号','目录状态','条号','章节路径','候选条文','PDF起页','PDF止页','原件链接','来源ID','单元ID','包内文件','复核提示','审核状态'])
        n=0
        for r in db.execute("select * from evidence where kind='article' order by unit_id"):
            n+=1
            out.writerow(excel([r['section'],r['title'],r['catalog_code'],r['catalog_status'],r['label'],
                    ' / '.join(json.loads(r['heading_path'])),r['body_text'],r['page_start'],r['page_end'],
                    r['url'],r['source_id'],r['unit_id'],r['member'],r['flags'],'待审核']))
    assert n==counts['articles']
    with (BASE/'待补正文.csv').open(encoding='utf-8-sig') as f: queue=list(csv.DictReader(f))
    status=collections.Counter(r['处理情况'] for r in queue)
    assert len(queue)==counts['sources']-counts['any_text']
    report.update(ocr=dict(status=status,pages=sum(int(x['识别页数']) for x in queue),
        nonempty_pages=sum(int(x['识别非空页数']) for x in queue),queue_pdf_pages=sum(int(x['文件总页数']) for x in queue)))
    report.update(article_body_hashes=db.execute("SELECT count(distinct body_sha256) FROM units WHERE kind='article'").fetchone()[0])
    report.update(article_rows_by_catalog_status=dict(db.execute("select catalog_status,count(*) from evidence where kind='article' group by catalog_status")))
    print(report['ocr'],report['article_rows_by_catalog_status'],flush=True)
    db.close()
    (BASE/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    note="""# 民航公开语料检索包 2026-12-15

直接用 Excel 打开 目录.csv 和 条款.csv。按“来源ID”关联记录。条款表保留了历史版本、同文多载体和自动切分候选，尚待人工审核。目录标注的效力不能替代指定日期的版本判断。

在解压目录用 Python 3 运行下面的命令，搜索结果包含来源链接。默认筛选目录标为有效的记录。加 --status 全部 可同时查阅旧版。

    python -X utf8 caac_search.py 外来物 --label 第七十六条
    python -X utf8 caac_search.py 紧急事件 --title 民用航空安全信息管理规定 --label 第十四条
    python -X utf8 caac_search.py 适航 --ocr --limit 2

本包包含 SQLite、清单和检索程序。原始附件、网页与坐标块保存在项目完整版中。本包只通过网址回查原件。OCR 页单独存放，部分长文仅识别首页，详见待补正文.csv。
"""
    (BASE/'使用说明.md').write_text(note,encoding='utf8')
    shutil.copyfile(ROOT/'scripts/caac_search.py',BASE/'caac_search.py')
    package=BASE.parent/f'民航语料检索包-{DATE}.zip'
    temp=package.with_suffix('.tmp')
    with zipfile.ZipFile(temp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=2) as z:
        for name in ['使用说明.md','目录.csv','条款.csv','缺件.csv','待补正文.csv','复核清单.csv',
                     'manifest.jsonl','corpus.sqlite3','report.json','link-audit.json','originals.sha256','caac_search.py']:
            z.write(BASE/name,name)
    with zipfile.ZipFile(temp) as z:assert z.testzip() is None
    move(temp,package)
    with package.open('rb') as f:
        checksum=hashlib.file_digest(f,'sha256').hexdigest()
    package.with_suffix('.zip.sha256').write_text(checksum+'  '+package.name+'\n',encoding='utf8')
    print('released',package.stat().st_size,flush=True)
if __name__=='__main__':release()
