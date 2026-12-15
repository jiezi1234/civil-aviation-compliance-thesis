"""Rule-based candidates. Structural units remain traceable to the raw block sequence."""
import re,hashlib,unicodedata,collections
CN=r'〇零一二三四五六七八九十百千万两'
NUM=rf'[{CN}0-9０-９]+'
ARTICLE=re.compile(rf'^第\s*({NUM}(?:[.．]{NUM})?)\s*条(?:之{NUM})?(?![款项]|所述|规定的|中规定|第[一二三四五六七八九十0-9]+[款项])')
HEADING=re.compile(rf'^第\s*{NUM}\s*([编章节])')
APP=re.compile(r'^(?:附[录件表]|附件表)\s*[A-ZＡ-Ｚ0-9一二三四五六七八九十]+(?:[：:、\s]|$)')
SECTION=re.compile(r'^([Ａ-ＺA-Z]?[0-9０-９]{1,3}(?:[.．][0-9０-９]{1,3}){1,5})(?=[ \u3000\u4e00-\u9fff]|$)')
ITEM=re.compile(rf'(?m)^[（(][{CN}]+[）)]')
CJK=r'[\u3400-\u9fff]'
def clean(t):
    t=unicodedata.normalize('NFC',t).replace('\x07','\t').replace('\u200b','').replace('\ufeff','')
    t=re.sub('[\x00-\x08\x0e-\x1f]','',t)
    t=re.sub(r'[ \u00a0\u3000\r\n]+',' ',t.strip())
    t=re.sub(r'(?<='+CJK+') (?='+CJK+')','',t)
    return re.sub(r'^(第[\d.．'+CN+r']+条(?:之['+CN+r']+)?)\s*',r'\1　',t).rstrip()
def digest(s):return hashlib.sha256(s.encode()).hexdigest()
AP_SHA='fd9cf306d0722c91f69edb6da8c0eb85da50853eff833b8bb9dd29f705cce921'
def split(doc,sha=''):
    if doc['engine']=='pdf-pages':
        for i,(p,_,s) in enumerate(doc['blocks']):
            yield dict(kind='table',label='',heading_path=[],body_text=s,body_sha256=digest(s),
                       page_start=p,page_end=p,spans=[[i,0,len(s)]])
        return
    skip=set(doc.get('omit',[])); bad=set(doc.get('garbled',[]))
    lines=[]
    for i,(p,loc,s) in enumerate(doc['blocks']):
        if i in skip or p in bad:continue
        if doc['engine']=='pymupdf' and re.fullmatch(r'[—–－-]\s*[0-9０-９]{1,4}\s*[—–－-]',s.strip()):continue
        t=clean(s)
        if sha==AP_SHA and p in (11,12):t=t.replace('９','，')
        if not t:continue
        lines.append((i,p,t))
    if not lines:return
    # Inspect structure across the entire constituent before choosing a parser.
    articles=sum(bool(ARTICLE.match(t)) for _,_,t in lines)
    sections=sum(bool(SECTION.match(t)) for _,_,t in lines)
    headings={};current=[];length=0; label='';mode='passage'
    def flush():
        text='';spans=[];pdf=doc['engine']=='pymupdf'
        for i,p,t in current:
            if text:
                newline=not pdf or bool(ITEM.match(t)) or re.match(r'^(?:[0-9]+[.、．]|[（(][0-9]+[)）])',t) or text.endswith(('。','；','：','！','？'))
                if newline:text+='\n'
                elif text[-1].isascii() and t[0].isascii() and text[-1].isalpha() and t[0].isalpha(): text+=' '
            off=len(text);text+=t
            spans.append([i,off,len(text)])
        return dict(kind=mode,label=label,heading_path=list(headings.values()),body_text=text,
                    body_sha256=digest(text),page_start=current[0][1] if pdf else None,
                    page_end=current[-1][1] if pdf else None,spans=spans)
    for j,(i,p,t) in enumerate(lines):
        a=ARTICLE.match(t)
        sec=SECTION.match(t) if articles<3 and sections>=3 else None
        h=HEADING.match(t) if len(t)<85 else None
        is_app=APP.match(t) and len(t)<90
        if '……' in t or re.search(r'\.{5,}',t): a=sec=h=None
        if h or is_app:
            if current: yield flush()
            level={'编':0,'章':1,'节':2}[h[1]] if h else 0
            headings={k:v for k,v in headings.items() if k<level}
            headings[level]=t
            current=[];length=0;mode='passage' if h else 'appendix';label=''
            continue
        if a or sec or (mode in ('passage','appendix','table') and length>=650) or length>12000:
            if current: yield flush()
            current=[];length=0
            if a:
                mode='article'; label=a[0].replace(' ','')

            elif sec:
                mode='section';label=sec[1]
            elif mode not in ('appendix','table'):
                mode='passage';label=''
        if mode=='passage' and doc['engine'] in ('xls','xlsx'):mode='table'
        current.append((i,p,t));length+=len(t)
    if current:yield flush()
def chunks(entry):
    s=entry['body_text']
    items=[x.start() for x in ITEM.finditer(s)]
    part=len(items)>=2 and items[0]<=320 and '：' in s[:items[0]]
    lead=s[:items[0]].rstrip() if part else ''
    starts=items if part else [0]
    for lo,hi in zip(starts,starts[1:]+[len(s)]):
        while lo<hi:
            end=min(lo+700,hi)
            if end<hi:
                cut=max(s.rfind(c,lo+300,end) for c in '。；\n')
                if cut!=-1:end=cut+1
            content=s[lo:end].rstrip()
            if content:
                yield dict(context_end=len(lead),evidence_start=lo,evidence_end=lo+len(content),
                           search_text=(lead+'\n' if lead else '')+content)
            lo=end
