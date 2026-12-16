"""Review 4. Row IDs below are zero-based in a SHA-locked queue, never in a live feed."""
import csv
import gzip
import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import pymupdf
from caac_quality import BASE, OUT, check_originals, clean, digest, make_trial, norm, tag
from caac_recheck import read_nines, write_csv
from caac_review3 import SECOND, THIRD, canon, csv_rows

OUT4=BASE.parent/'review4-2026-12-15'
SHA='738c3dbc9d1893a3143d62f4b1404bd1d6ebcfa132c9ace4a405fcd9efb660e0'
PASS,ALT,JOIN,SIDE,BLOCK='补充试抽取','同源对照','回接续句','另存结构证据','暂缓抽取'
VISUAL=Path(__file__).with_name('caac_review4_visual.txt').read_text(encoding='utf-8-sig').splitlines()


def queue():
    if hashlib.sha256((THIRD/'证据不足.csv').read_bytes()).hexdigest()!=SHA:
        raise ValueError('Queue changed. Revalidate snapshot-specific decisions.')
    return csv_rows(THIRD,'证据不足')


def read_data():
    docs=defaultdict(list)
    data,checked={},{}
    with closing(sqlite3.connect((BASE/'corpus.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        for i,q in enumerate(queue()):
            r=dict(db.execute('SELECT * FROM evidence WHERE unit_id=?',(q['单元ID'],)).fetchone())
            assert r['body_sha256']==q['原文哈希'] and r['file_sha256']==q['文件哈希']
            assert r['catalog_status']=='有效' and r['review_status']=='pending'
            data[i]=r
            docs[r['doc_version_id']].append(i)
        for i in (376,471,522):
            r=data[i]
            nxt=db.execute("SELECT * FROM evidence WHERE kind='article' AND doc_version_id=? AND unit_id>? ORDER BY unit_id LIMIT 1",(r['doc_version_id'],r['unit_id'])).fetchone()
            data[-i]=dict(nxt)
            docs[r['doc_version_id']].append(-i)
        for group in docs.values():
            doc=[data[i] for i in group]
            check_originals(db,BASE,doc,checked)
            r=doc[0]
            with gzip.open(BASE/'blocks'/(r['file_sha256']+'.json.gz'),'rt',encoding='utf8') as f:
                obj=json.load(f)
            if r['member']:
                obj=next(x for x in obj['members'] if x['member']==r['member'])
            b=obj['blocks']
            skip=set(obj.get('omit',[]))
            suspect=[x for x in doc if x['engine']=='pymupdf' and '９' in x['body_text']]
            evidence={}
            if suspect:
                with pymupdf.open(BASE/r['path']) as pdf:
                    evidence=dict(read_nines(pdf,suspect,b))
            for i in group:
                x=data[i]
                x['glyphs']=evidence.get(x['unit_id'],[])
                x['page_map']=[(hi,b[n][0]) for n,lo,hi in json.loads(x['spans'])]
                x['after_blocks']=[]
                if i in (164,314,403,407,454,456,472,473,528):
                    nxt=db.execute("SELECT spans FROM evidence WHERE kind='article' AND doc_version_id=? AND unit_id>? ORDER BY unit_id LIMIT 1",(x['doc_version_id'],x['unit_id'])).fetchone()
                    for n in range(x['last_block']+1,json.loads(nxt['spans'])[0][0]):
                        p,_,t=b[n]
                        if n in skip or re.fullmatch(r'[—–－-]\s*[0-9０-９]{1,4}\s*[—–－-]',t.strip()):
                            continue
                        assert p not in obj.get('garbled',[])
                        x['after_blocks'].append([n,p,clean(t)])
    return data,len(checked)


def fix(r):
    t=list(r['body_text'])
    for pos,pg,n,font,gid,ch in r['glyphs']:
        if ch=='，' and font=='GW-E-BX':
            assert t[pos]=='９'
            t[pos]='，'
    return ''.join(t)


def old_items():
    for folder,name in ((OUT,'试抽取'),(SECOND,'补充试抽取'),(THIRD,'补充试抽取')):
        with (folder/(name+'.jsonl')).open(encoding='utf8') as f:
            yield from map(json.loads,f)


def review(data):
    src=queue()
    result,extra,found,withdraw={},[],[],[]
    samples={v:k for k,v in json.loads((BASE/'sample-check.json').read_bytes()).items()}
    old={x['unit_id']:(x['source_id'],tag(x['label'])) for x in old_items()}
    used=set(old.values())
    texts={i:fix(r) for i,r in data.items()}

    def put(i,status,why,links=()):
        assert 0<=i<562 and i not in result,(i,why,result.get(i))
        result[i]=(status,why,[data[j]['unit_id'] for j in links])

    def publish(i,why,t=None,joins=(),alts=(),end=None,blocks=()):
        r=data[i]
        if t is None:
            t=texts[i]
        assert norm(t).startswith(norm(r['label'])) and len(norm(t))>len(norm(r['label'])),i
        assert not re.search('[\ufffd\ue000-\uf8ff]',t),i
        k=r['source_id'],tag(r['label'])
        assert k not in used,(i,k)
        used.add(k)
        r.update(proposed=t,change=why if t!=r['body_text'] else '',joined=[data[j]['unit_id'] for j in joins],
                 alternates=[data[j]['unit_id'] for j in alts])
        x=make_trial(r,samples)
        if end:
            x['page_end']=end
        elif joins:
            x['page_end']=data[joins[-1]]['page_end']
        elif r['page_start'] and texts[i].startswith(t):
            x['page_end']=next(p for hi,p in r['page_map'] if hi>=len(t))
        x.update(fourth_check=why,extra_blocks=list(blocks))
        extra.append(x)
        put(i,PASS,why,[*joins,*alts])
        for j in joins:
            assert data[j]['doc_version_id']==r['doc_version_id']
            if j<0:
                replaced=data[j]['unit_id']
                assert replaced in old
                withdraw.append([replaced,r['unit_id'],r['title'],data[j]['label'],why])
            else:
                put(j,JOIN,'条内引用或续句，随前一条保存',[i])
        for j in alts:
            assert data[j]['source_id']==r['source_id'] and tag(data[j]['label'])==k[1]
            put(j,ALT,why,[i])

    def many(seq,why,status=SIDE):
        for i in seq:
            put(i,status,why)

    def prefix(i,marker):
        t=texts[i]
        return t[:list(re.finditer(r'\S',t))[norm(t).index(marker)-1].end()]

    def sentences(i,n):
        t=texts[i]
        return t[:list(re.finditer(r'。|(?<!\d)\.',t))[n-1].end()]

    def reconnect(indices,trim=None):
        parts=[texts[i] for i in indices]
        if trim:
            parts[-1]=prefix(indices[-1],trim)
        for a,b in zip(indices,indices[1:]):
            assert int(data[b]['unit_id'].split(':U')[-1])==1+int(data[a]['unit_id'].split(':U')[-1]),(a,b)
        publish(indices[0],'前文「'+norm(parts[0])[-12:]+'」引出续行条号，按原件顺序接回',''.join(parts),indices[1:])

    def append(i,join=None,cut=None,alts=()):
        origin=i if join is None else join
        blocks=data[origin]['after_blocks']
        t=texts[i]+('' if join is None else texts[join])
        raw=t+''.join(s for n,p,s in blocks)
        if cut:
            stop=norm(raw).index(cut,len(norm(t)))
            raw=raw[:list(re.finditer(r'\S',raw))[stop-1].end()]
        assert len(raw)>len(t)
        refs=[]
        for n,p,s in blocks:
            if len(t)>=len(raw):
                break
            refs.append([n,min(len(s),len(raw)-len(t))])
            t+=s
            end=p
        publish(i,'回读原块，补回被误识别为标题的引文和后续正文',raw,
                [] if join is None else [join],alts,end,refs)

    # Last articles. Number of complete sentences before forms, notices and annexes.
    one=[13,21,35,36,37,39,40,51,65,66,76,77,79,97,99,100,101,102,109,111,113,
         114,115,116,117,120,129,135,137,139,144,148,156,157,158,162,165,166,169,
         172,207,208,216,229,230,232,238,243,256,257,260,272,273,286,330,331,332,490]
    two=[11,12,15,16,17,30,38,47,48,67,78,80,124,125,126,127,136,147,150,176,178,
         197,214,217,222,227,228,237,239,319,333,398,419,423,554,555,560]
    for i in one+two+[218]:
        body=sentences(i,1 if i in one else (2 if i in two else 3))
        suffix=norm(texts[i][len(body):])
        assert suffix,i
        publish(i,'正文已完句，分离后接的「'+suffix[:16]+'」及后文',body)

    publish(0,'一行含第五、第六两条，按条号拆开',prefix(0,'第六条'))
    publish(1,'分出上一行中的第六条后编号连续')
    def recover(anchor,t,p,q):
        r=data[anchor]
        label=re.match(r'第.+?条',t)[0]
        assert (r['source_id'],tag(label)) not in used
        found.append(dict(candidate_id=r['doc_version_id']+':recovered-'+label,source_id=r['source_id'],
                          doc_version_id=r['doc_version_id'],title=r['title'],label=label,body_text=t,
                          body_sha256=digest(t),page_start=p,page_end=q,url=r['url'],path=r['path'],
                          file_sha256=r['file_sha256'],review_status='pending',
                          evidence='原始网页第五条后半段' if anchor==0 else '对照本文件第3至6页重读'))
    recover(0,texts[0][texts[0].index('第六条'):],None,None)
    for n,t in enumerate(VISUAL,1):
        i=next((j for j in range(54,65) if t.startswith(data[j]['label'])),None)
        p=3 if n<=5 else 4 if n<=10 else 5 if n<=14 else 6
        q=5 if n==10 else p
        if i is None:
            recover(54,t,p,q)
        else:
            assert data[i]['page_start']==p
            publish(i,'核对PDF第3至6页，恢复乱码并按页内条号重切',t,end=q)
    for i in [167,168,173,174]:
        publish(i,'原页相邻编号确有跳跃，保留原号，不补写缺失条文')
    publish(68,'PDF第7页末字为逗号，后接第十六条，保留原标点')
    publish(394,'PDF第18页(c)款显示罗马数字，恢复Ⅲa及Ⅲb',
            texts[394].replace('Шa','Ⅲa').replace('Шb','Ⅲb'))
    publish(300,'批准函不可转让是完整短句，下一章另起')
    publish(82,'目录后正文第一章从第一条重新开始')
    for i in [49,69,83,84,85,110,118,119,510,511]:
        body=re.sub(r'(?<=。)\s*(?:—[0-9０-９]*—|[346])\s*$','',texts[i])
        assert body!=texts[i],i
        publish(i,'分离末句后的页码或版面横线',body)
    for i in [26,27,28,29,50,103,104,105,106,107,209,210,211,212,213,311,315,442,447,463,465,508]:
        t=texts[i]
        stop=t.rfind('。')+1
        assert stop and stop<len(t.rstrip()),i
        publish(i,'分离下一个标题「'+norm(t[stop:])[:30]+'」',t[:stop])
    for i,marker in {310:'［第34.4',313:'［第34.63',316:'［第34.83',317:'关于《',
                     356:'应急设施',363:'进气系统',375:'［第33.13',405:'C章',406:'G章',
                     412:'E章运动驾驶员',445:'附件术语解释',462:'［第34.4',467:'［第34.63',
                     468:'［第34.65',469:'［第34.83',474:'C章',475:'G章',476:'I-J章',477:'L-N章'}.items():
        body=prefix(i,marker)
        assert norm(body)[-1] in '。.]〕］',i
        publish(i,'分出下一章、备用条号、说明或附件，分界处为「'+marker+'」',body)
    for i in [18,19,20,42,43,73,98,112,195,196,203,259,516]:
        publish(i,'结合下一条起点核实列项或引用边界，保留原标点和所引附件名称')
    for i in [266,358,359,379,396,408,409,410,411,415,416,417,418,439,441,446,
              470,495,499,503,504,506,507,509,521,523,544,545,548,553,561]:
        t=norm(texts[i])
        assert '跨过乱码页' not in src[i]['原复核信号'] and t[-1] in '。.〕］]',i
        assert not re.search('。第[一二三四五六七八九十百]{1,8}条',t),i
        publish(i,'核对起止块和下条位置，长段在原条号下连续展开，保留长正文及分块')
    for i in [337,357,366,369,377,524]:
        publish(i,'末项是删除、备用或修订注，保留原标记及条号')
    for group in [(23,24),(32,33),(180,181),(183,184),(200,201),(219,220),
                  (224,225),(234,235),(253,254),(262,263),(267,268),
                  (344,345),(351,352),(361,362),(364,365),(376,-376),
                  (413,414),(424,425,426,427),(432,433),(436,437,438),(449,450),
                  (452,453),(458,459),(471,-471),(479,480),(484,485),(487,488),
                  (491,492),(497,498),(501,502),(513,514),(522,-522),(530,531),
                  (537,538),(540,541,542),(546,547),(557,558)]:
        reconnect(group)
    reconnect((367,368),'电气系统和设备')
    reconnect((400,401),'F章')
    for i in [25,31,34,72,74,175,179,182,185,186,198,199,202,204,221,223,226,233,
              236,252,255,261,264,265,269,353,360,373,399,404,428,429,430,431,435,
              448,451,457,460,478,481,482,486,489,493,494,496,505,512,515,529,535,
              539,552,556,559]:
        publish(i,'对照前后条号，另一次出现为引用、附件或错切续句，保留独立正文')
    publish(483,'上下条为第二百二十三、二百二十五条，原文以“规定的”起句')
    for i in (164,454,472,528):
        append(i)
    append(314,cut='［第34.65')
    append(402,join=403)
    append(407,cut='I－N章')
    append(473,cut='B章运输类')
    supplement=norm(texts[456]+''.join(t for _,_,t in data[456]['after_blocks'])).split('C章结构')[0]
    assert canon(supplement)==canon(prefix(455,'C章结构'))
    append(456,cut='C章结构',alts=[455])


    for i,j,n in [(5,4,2),(9,7,1),(279,278,2),(283,281,1),(294,290,1),(299,297,1),
                  (304,302,1),(324,322,2)]:
        a,b=sentences(i,n),sentences(j,n)
        assert canon(a)==canon(b),(i,j)
        publish(i,'两份载体的正文相同，按原件分出后接的说明、附件或表格',a,alts=[j])
    for i,j in [(277,276),(291,287),(292,288),(293,289),(298,296)]:
        assert canon(texts[j]).startswith(canon(texts[i]))
        publish(i,'网页多出的文字属于下一章或下一条，按PDF条号边界保留正文',alts=[j])
    for i,j in [(282,280),(285,284),(387,380)]:
        assert re.sub(r'[;、\\]','',canon(texts[i]))==re.sub(r'[;、\\]','',canon(texts[j]))
        publish(i,'逐字对齐，仅有列项标点或转义符差异，保留PDF写法',alts=[j])
    assert canon(texts[321])==canon(texts[323])
    publish(323,'两份正文一致，说明中的计量法第十条属于引文',alts=[321])
    assert all(canon(sentences(i,2))==canon(texts[420]) for i in (421,422))
    publish(422,'三份载体施行和废止两句一致，分离申请表清单',sentences(422,2),alts=[420,421])
    t=texts[303]
    for digit,sup in [('8','⁻⁸'),('5','⁻⁵'),('3','⁻³')]:
        t,n=re.subn(r'10\s*-\s*'+digit,'10'+sup,t)
        assert n==1
    publish(303,'PDF第30至31页核实三处负指数，按上标转写，网页的指数错位',t,alts=[301])
    for i in [45,133]:
        assert norm(texts[i]).endswith('年平均=年合计÷12')
        publish(i,'末尾为完整算式，下一条另起，原页无句号')
    publish(149,'末项为（五）安全评估的结论，按五项清单保留')
    publish(258,'文末为事件标题示例，下一条开始填写其他字段')
    publish(395,'原始网页冒号后直接起第六十九条，保留原标点及本条两段')

    def conflict(i,j,reason):
        put(i,BLOCK,reason,[j])
        put(j,BLOCK,reason,[i])
    conflict(2,3,'网页写坠毁，PDF第3页写附毁，保留两种原字形')
    conflict(6,8,'PDF第6页多出均字，网页没有，不代改原件')
    conflict(318,320,'纸张规格在网页和PDF第3页均为乱码，无法可靠恢复尺寸单位')
    conflict(326,327,'网页保留重量容差，PDF对应位置乱码，暂不采用数值')
    conflict(328,329,'部门名称在两载体中分别为委员会和委会，保留差异')
    for i,why in [(381,'其它与其他用字不同'),(382,'专家评审与评审有别'),
                  (383,'训练大纲、计划及实际执行的表述有别'),
                  (384,'罚款上下限有实质差异'),(385,'罚款下限有实质差异'),(386,'罚款下限有实质差异')]:
        conflict(i,i+7,why+'，需另核公布及修改版本')
    for i in [305,306]:
        assert norm(texts[i])==norm(texts[i+2])
        conflict(i,i+2,'网页与PDF各有两条内容不同的第二十三条，分别留档，不推定后一条编号')
    many([14],'第四条停在整理、编辑、之后即转附件一，原页存在乱码，正文可能缺段',BLOCK)
    many([22],'PDF第7页以是否收尾，第8页直接起第二十九条，原件未提供完整续句',BLOCK)
    many([334],'网页第八条止于逗号，紧接第九条，缺少独立载体确认末句',BLOCK)
    many([397],'原始网页止于限制条件下进，下一条已开始，不猜补缺字',BLOCK)
    many([10,75,90,177,205,206,231,274,275],'申请表、委托书、程序说明或裁量事项中引用条号，按所属段落保留')
    many([52,53,81,89,95,96,108,128,138,142,143,160,161,163,170,244,245,246,271],
         '咨询通告或办事程序对规章条号的援引、解释或索引，保留载体上下文')
    many([70,71,86,87,88,93,94,140,141,145,146,*range(187,195),*range(247,252)],
         '参考资料、答复、示例或对照中的引文，按被引文件和章节另行关联')
    many([121,122,123],'低空飞行服务培训大纲的课程项目与课时，按课程结构保留')
    many([295,325],'正文后编写说明中的引用，分开保存说明')
    many([159],'指南内摘录第五十三条后转入负压隔离设施说明及表2-5，按指南和引文保存')
    many([171],'中英文通信用语对照，需保留用语和对应场景')
    many([41,44,46,91,92,130,131,132,134],'气象观测的符号或统计表，保留原单元格、列名与注释')
    many([151,152,153,154,155,215,240,242,309,312,343,354,370,371,374,378,434,440,
          443,444,461,466,525,526,543,549,550],'对照、限值或适用条件依赖表格行列，纯文本不能作为独立条文')
    many([241,270,355,500],'示意图与正文合读，保留图题及原页')
    many([335,336,338,339,340,342,346,347,348,349,350,372,464,517,527,532,534,536,551],
         '公式、上下标或运算符丢失，保留原页图像，不将扁平数值作为关系')
    many([341,518,519,520,533],'跨越基线跳过的乱码页，可能遗漏其他条文和公式，按整页重建',BLOCK)
    assert set(result)==set(range(562)),sorted(set(range(562))-result.keys())
    return result,extra,found,withdraw



def compile_pages(out,data,results):
    """Assemble unaltered original pages, deduplicated within each source, with bookmarks."""
    docs=defaultdict(list)
    for i in range(562):
        status,why,_=results[i]
        r=data[i]
        if r['engine']!='pymupdf':
            continue
        if (status==BLOCK or (status==SIDE and why.startswith(('气象','对照','示意','公式','中英','低空')))
                or i in (45,133,167,173,303,394) or 54<=i<=64):
            docs[r['doc_version_id']].append(i)
    index={}
    toc=[]
    with pymupdf.open() as book:
        for entries in docs.values():
            r=data[entries[0]]
            pages=set()
            ranges={}
            for i in entries:
                x=data[i]
                start,stop=x['page_start'],x['page_end']
                if i==14:
                    stop=start+1
                if i in (22,152,154,155):
                    stop+=1
                if i==56:
                    stop=4
                ranges[i]=(start,stop)
                pages.update(range(start,stop+1))
            offsets={}
            with pymupdf.open(BASE/r['path']) as pdf:
                toc.append([1,r['title']+'  '+r['source_id'],len(book)+1])
                for p in sorted(pages):
                    assert 1<=p<=len(pdf)
                    offsets[p]=len(book)+1
                    book.insert_pdf(pdf,from_page=p-1,to_page=p-1,links=False,annots=False,
                                    widgets=False,final=int(p==max(pages)))
                for i,(a,b) in ranges.items():
                    index[i]=(offsets[a],offsets[b],a,b)
                    toc.append([2,f"{data[i]['label']}   原件第{a}页",offsets[a]])
        book.set_toc(toc)
        book.set_metadata({'title':'民航语料第四轮复核 · 原页证据册'})
        book.save(out/'原页证据册.pdf',garbage=3,deflate=True,no_new_id=True)
        return index,len(book)


def emit(path,items):
    with path.open('w',encoding='utf8',newline='\n') as f:
        for r in items:
            print(json.dumps(r,ensure_ascii=False,separators=(',',':')),file=f)


def run(out):
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    out.mkdir(parents=True,exist_ok=True)
    data,nfiles=read_data()
    results,extra,found,withdraw=review(data)
    index,npages=compile_pages(out,data,results)
    emit(out/'补充试抽取.jsonl',extra)
    emit(out/'单列找回条文.jsonl',found)
    removed={w[0] for w in withdraw}
    write_csv(out/'旧集替换清单.csv','原单元ID|回接目标ID|文件名|原标签|原因',withdraw)
    def combined():
        for x in old_items():
            if x['unit_id'] not in removed:
                yield x
        yield from extra
    emit(out/'合并试抽取.jsonl',combined())
    lookup={x['unit_id']:x for x in extra}
    records=[]
    evidence=[]
    changes=[]
    for i,q in enumerate(queue()):
        r=data[i]
        status,reason,refs=results[i]
        uid=r['unit_id']
        meta={k:r[k] for k in ('unit_id','doc_version_id','source_id','title','label','path','url',
                               'file_sha256','body_sha256','page_start','page_end','spans','body_text')}
        meta.update(decision=status,reason=reason,related=refs,book_pages=index.get(i),
                    comma_offsets=[v[0] for v in r['glyphs'] if v[3]=='GW-E-BX' and v[-1]=='，'])
        if status==PASS:
            new=lookup[uid]
            if new['body_sha256']!=r['body_sha256']:
                changes.append(dict(meta,proposed=new['body_text'],proposed_sha256=new['body_sha256'],
                                    source_unit_ids=new['source_unit_ids'],extra_blocks=new['extra_blocks']))
        else:
            evidence.append(meta)
        records.append([uid,status,reason,r['title'],r['label'],r['page_start'],r['page_end'],
                        *index.get(i,['','','','']),'|'.join(refs),q['原复核信号'],q['前文'],q['原条开头'],
                        q['原条末尾'],q['后文'],r['url'],r['source_id'],r['body_sha256'],r['file_sha256']])
    emit(out/'原件分流证据.jsonl',evidence)
    emit(out/'修正对照.jsonl',changes)
    header='单元ID|第四轮结论|判断依据|文件名|条号|PDF起页|PDF止页|证据册起页|证据册止页|摘录原件起页|摘录原件止页|关联单元ID|原复核信号|前文|原条开头|原条末尾|后文|原件链接|来源ID|原文哈希|文件哈希'
    write_csv(out/'逐条复核.csv',header,records)
    for name,status in [('暂缓抽取',BLOCK),('结构证据',SIDE)]:
        write_csv(out/(name+'.csv'),header,[r for r in records if r[1]==status])
    prior=sum(1 for _ in old_items())
    stats=dict(输入行数=len(records),涉及来源数=len({r['source_id'] for r in data.values()}),核对文件数=nfiles,
               复核结果=dict(Counter(r[1] for r in records)),正文变动=len(changes),单列找回=len(found),
               旧试抽取=prior,回接旧集条数=len(removed),合并试抽取=prior-len(removed)+len(extra),
               证据册页数=npages,证据册关联行数=len(index))
    text=json.dumps(stats,ensure_ascii=False,indent=2)
    (out/'复核报告.json').write_text(text+'\n',encoding='utf8',newline='\n')
    print(text)


if __name__=='__main__':
    run(OUT4)

