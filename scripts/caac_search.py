"""Search the local corpus using only the Python standard library."""
import argparse,sqlite3,sys
from pathlib import Path
BASE=Path(__file__).resolve().parent
if not (BASE/'corpus.sqlite3').exists():BASE=BASE.parent/'data/caac/2026-12-15'
def main():
    ap=argparse.ArgumentParser(description='民航原文检索，默认只查目录标为有效的记录。')
    ap.add_argument('keyword',nargs='?',default='',help='正文中连续出现的字词')
    ap.add_argument('--title',default='',help='标题或文号包含的字词')
    ap.add_argument('--label',help='例如 第十四条')
    ap.add_argument('--section',choices=['FLFG','MHGZ','GFXWJ','BZGF'])
    ap.add_argument('--status',choices=['有效','失效','废止','历史版本','全部'],default='有效')
    ap.add_argument('--kind',choices=['article','section','passage','notice','table','appendix','contents_candidate'])
    ap.add_argument('--id',help='按单元 ID 直接定位，忽略其他检索条件')
    ap.add_argument('--limit',type=int,default=5)
    ap.add_argument('--full',action='store_true',help='输出完整单元')
    ap.add_argument('--ocr',action='store_true',help='单独检索未经人工校对的扫描识别页')
    ap.add_argument('--articles',action='store_true',help='检索复核后的条文集 v1，默认仍检索原库')
    args=ap.parse_args()
    database=BASE/'corpus.sqlite3'
    if args.articles:
        if args.ocr or args.kind not in (None,'article'):
            ap.error('--articles 只包含条文，不能与 --ocr 或其他单元类型同时使用。')
        database=BASE.parent/'articles-v1-2026-12-15'/'corpus.sqlite3'
        if not database.is_file():
            ap.error('未找到条文集 v1，请在项目中运行 scripts/caac_articles.py。')
    db=sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    filters=[];values=[]
    if args.id:
        filters.append('unit_id=?');values.append(args.id)
    else:
        for col,value in [('section',args.section),('kind',args.kind),('label',args.label),
                         ('catalog_status',None if args.status=='全部' else args.status)]:
            if value:filters.append(col+'=?');values.append(value)
        if args.title:
            filters.append('(instr(title,?) or instr(catalog_code,?))');values.extend([args.title]*2)
        if args.keyword:
            filters.append('instr(body_text,?)');values.append(args.keyword)
    if args.ocr and (args.kind or args.label or args.id):
        ap.error('OCR 只按页定位，请用关键词、--title、--section 或 --status。')
    view='evidence'
    if args.ocr:
        view="""(SELECT o.body_text,o.page page_start,o.page page_end,s.catalog_status,s.title,s.section,
                     s.catalog_code,'OCR 待核' kind,NULL label,o.doc_version_id unit_id,f.path,f.url,
                     NULL member,'扫描识别可能漏字或误读数字，请对照原页' flags
              FROM ocr_pages o JOIN sources s USING(source_id) JOIN files f ON f.sha256=o.sha256 AND f.source_id=o.source_id)"""
    query='SELECT * FROM '+view+' WHERE '+(' AND '.join(filters) or '1')+' LIMIT ?'
    print('目录状态仅用于筛选。条文和版本均待复核。')
    found=0
    for hit in db.execute(query,values+[max(1,args.limit)]):
        found+=1
        txt=hit['body_text']
        if not args.full and len(txt)>340:
            k=max(0,txt.find(args.keyword)-90)
            txt=('…' if k else '')+txt[k:k+340]+('…' if k+340<len(txt) else '')
        print(f"\n{found}. [{hit['catalog_status']}] {hit['title']}  {hit['label'] or hit['kind']}")
        loc=' PDF 第{}–{}页'.format(hit['page_start'],hit['page_end']) if hit['page_start'] else ''
        print(hit['unit_id'],loc)
        print(txt)
        print(hit['url'],hit['member'] or '')
        if (BASE/hit['path']).is_file():print(BASE/hit['path'])
        if hit['flags']:print('该来源需核对',hit['flags'])
    if not found:print('当前条件下无命中。可用 --status 全部 纳入历史来源。')
    db.close()
if __name__=='__main__':main()
