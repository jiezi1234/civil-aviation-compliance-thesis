"""Independently re-read original files, audit page titles and all body links."""
import json,hashlib,re
from urllib.parse import urljoin
from concurrent.futures import ThreadPoolExecutor
from caac_collect import BASE,rows,links,page,valid
from caac_prepare import parts
def check(row):
    sid=row['source_id']
    d=json.loads((BASE/'crawl'/(sid+'.json')).read_bytes())
    result={'files':0,'page_ok':False,'missing':[],'corrupt':[],'unmapped':[]}
    for m in parts(d):
        if 'error' in m:
            result['missing'].append(m.get('link',m.get('url')))
        elif valid(m):result['files']+=1
        else:result['corrupt'].append(m.get('file'))
    if 'file' not in d['page']:return result
    tree=page(d['page'])
    body=tree.xpath('//div[@class="content"]|//*[@id="liAll"]')
    norm=lambda s:re.sub(r'\s','',s or '')
    result['page_ok']=bool(body) and norm(tree.findtext('.//title'))==norm(row['title'])
    urls={m['link'] for m in d.get('attachments',[])}
    expected={m['link'] for m in links(tree,d['page']['url'])}
    if urls!=expected:result['unmapped'].extend(expected^urls)
    if body:
        for a in body[0].xpath('.//a[@href]|.//img[@src]|.//iframe[@src]'):
            href=(a.get('href') or a.get('src') or '').strip()
            target=urljoin(d['page']['url'],href).replace('http://www.caac.gov.cn/','https://www.caac.gov.cn/')
            if target not in urls and target!='https://www.caac.gov.cn/':result['unmapped'].append(target)
    return result
def audit():
    data=rows()
    summary={'catalog':len(data),'titles_and_body':0,'sha256_pass':0,'missing':[],'corrupt':[],'unmapped':[]}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i,d in enumerate(pool.map(check,data),1):
            summary['titles_and_body']+=int(d['page_ok'])
            summary['sha256_pass']+=d['files']
            for k in ('corrupt','missing','unmapped'):summary[k].extend(d[k])
            if i%500==0:print(i,flush=True)
    (BASE/'link-audit.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    print(summary)
    assert not summary['corrupt'] and not summary['unmapped'] and summary['titles_and_body']==len(data)
if __name__=='__main__':audit()
