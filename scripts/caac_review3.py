"""Evidence-based third pass for the 2,039 remaining rows of the frozen CAAC snapshot."""
import argparse
import csv
import gzip
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from caac_quality import BASE, OUT, TRAIL, check_originals, digest, make_trial, norm, tag, number
from caac_recheck import write_csv

SECOND = BASE.parent/'recheck-2026-12-15'
THIRD = BASE.parent/'review3-2026-12-15'
PASS = '补充试抽取'
COPY = '同源另版'
SIDE = '分结构保存'
DROP = '目录或占位'
MORE = '证据不足'

# Page-specific transcription from the rendered originals, NOT a global codec.
SIM = 'О为 ׂ基 ѹ位 ׁ培 澦《 澧》 澝、 எ际 ু组 ঳约 ஍附 ў件 澞。 ͧ（ Ј下 ͨ） Ԅ办 ী练 ͹： ҿ其 ࣫现 ԅ功 П主 І三 ঴级 џ价 Њ与 ଍运 Ӏ具 ͺ； ଎近 Ї上 ߿根 Ћ专 Љ不 Ѻ低 ߄有 ؙ审 ؚ客 ઀观 ੿见 ࣪环 ߃月 Ќ且 ࣿ生'
TOWER = ('Ʌ《 Ɇ》 ঄华 ޣ六 Ƚ、 Ⱦ。 䘆运 փ位 Ѱ为 ↛步 ਦ台 ↙正 δ（ ε） с下 у不 ᢶ技 ᨆ提 ࣗ务 '
         'ć“ Ĉ” 㓺组 㓽织 ਎变 ެ其 ࠼分 ф与 ޭ具 㿷见 ᡇ我 ᴿ有 п三 ਥ可 㓹练 ᢵ承 〇科 㿸观 ޢ公 '
         '਌取 ѱ主 㿾览 〈秒 㿿觉 ք低 р上 ᡆ成 ⧦现 ⧥环 䱺附 ᨅ描 㓼细 䱼陆 ᒩ平 ࣖ加 ᒪ年 ᴾ月')


def visual(r):
    k = r['doc_version_id'].split(':')[-1]
    raw = norm(r['body_text'])
    if k == '5bf49755002f':
        text = raw.translate(str.maketrans(dict(SIM.split())))
        for old, new in [('管制础', '管制基础'), ('II类以下简称类别', 'II类（以下简称类别'),
                         ('工作本流程', '工作基本流程'), ('能够实主要', '能够实现主要'),
                         ('全面实各种', '全面实现各种'), ('投入管制训', '投入管制培训')]:
            text = text.replace(old,new)
    elif k == '8524446b6601':
        text = raw.split('编写说明')[0].translate(str.maketrans(dict(TOWER.split())))
        if r['label']=='第十一条':
            assert '95.5秒' in text and '11.5秒' in text and '4秒' in text
            text = text.replace('95.5秒','95.5%').replace('11.5秒','11.5%')
    else:
        return
    assert text.endswith('。') and not re.search('[^\u4e00-\u9fffA-Za-z0-9，。！？：、“”（）；《》%:.]',text),text[:100]
    return text


def csv_rows(folder, name):
    with (folder/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))



import caac_segment as seg
def rebuild(obj,sha):
    converted = []
    pattern = re.compile(r'^(第\s*[一二三四五六]\s*百\s*)○(?=\s*[一二三四五六七八九]\s*条)')
    replaced = {}
    for i,(p,box,line) in enumerate(obj['blocks']):
        fixed = pattern.sub(r'\1〇',line)
        if line!=fixed:
            replaced[i] = seg.clean(line)
        converted.append((p,box,fixed))
    articles = []
    for x in seg.split(dict(obj,blocks=converted),sha):
        if x['kind']!='article':
            continue
        i,lo,hi = x['spans'][0]
        if i in replaced:
            assert norm(replaced[i]).replace('○','〇')==norm(x['body_text'][lo:hi])
            delta=len(replaced[i])-hi
            x['spans']=[[n,a+(delta if a else 0),b+delta] for n,a,b in x['spans']]
            x['body_text']=replaced[i]+x['body_text'][hi:]
            x['label']=x['label'].replace('〇','○')
            x['body_sha256']=digest(x['body_text'])
        articles.append(x)
    return articles

def read_snapshot(todo):
    records = {}
    checked = {}
    with closing(sqlite3.connect((BASE/'corpus.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        for src in sorted({x['来源ID'] for x in todo}):
            docs = defaultdict(list)
            for x in db.execute("SELECT * FROM evidence WHERE kind='article' AND source_id=? ORDER BY unit_id",(src,)):
                r = dict(x)
                docs[r['doc_version_id']].append(r)
                records[r['unit_id']] = r
            for doc in docs.values():
                check_originals(db, BASE, doc, checked)
                r = doc[0]
                with gzip.open(BASE/'blocks'/(r['file_sha256']+'.json.gz'),'rt',encoding='utf8') as f:
                    obj = json.load(f)
                if r['member']:
                    obj = next(x for x in obj['members'] if x['member']==r['member'])
                b = obj['blocks']
                if key(r)=='5ce5140fa23a':
                    rebuilt = rebuild(obj,r['file_sha256'])
                    assert len(rebuilt)==649
                    for n,y in enumerate(rebuilt,1):
                        assert number(y['label'].replace('○','零'))==n
                    doc[0]['rebuilt'] = rebuilt
                for x in doc:
                    spans = json.loads(x['spans'])
                    x['pages'] = [(hi,b[i][0]) for i,lo,hi in spans]
                    x['before'] = norm(''.join(y[2] for y in b[max(0,x['first_block']-3):x['first_block']]))[-90:]
                    if x['engine']=='lxml':
                        x['window'] = norm(''.join(y[2] for y in b[max(0,x['first_block']-8):x['last_block']+6]))
                    x['after'] = norm(''.join(y[2] for y in b[x['last_block']+1:x['last_block']+4]))[:90]
    return records, len(checked)


def canon(t):
    # Only compare layout and punctuation. Preserve decimal points and Roman numerals.
    s = norm(t)
    s = ''.join(chr(ord(c)-65248) if '！'<=c<='～' else c for c in s)
    return re.sub(r'(?<![0-9])\.|\.(?![0-9])','。',s.translate(str.maketrans('«»‹›','《》〈〉')))


def is_clean(t):
    return not re.search(r'[\ufffd\ue000-\uf8ff\U000f0000-\U0010ffffЀ-ӿࠀ-࿿Ⱦ]|\.{6}|…{5}',t)


def note_diff(a,b):
    left,right = canon(a),canon(b)
    if left==right:
        return '去空白并统一字符宽度、句号和书名号后相同'
    j = next((i for i,(u,v) in enumerate(zip(left,right)) if u!=v),min(len(left),len(right)))
    return '规范化后首处分歧在第%d字，分别为「%s」与「%s」'%(j+1,left[j:j+20] or '已结束',right[j:j+20] or '已结束')


def key(r):
    return r['doc_version_id'].split(':')[-1]


def category(r):
    k, p, t, j = key(r), r['page_start'], norm(r['body_text']), r['index']
    title = r['title']
    if (r['section']=='FLFG' and re.search('关于.*修改.*的决定$', title)) or title=='关于修订和废止部分民用航空规章的决定':
        return SIDE,'修订或废止决定，单独保留修改指令、被改文件与引文，不能用条号直接覆盖原条文'
    if k=='767e387cb649' and re.fullmatch(r'第25\.\d+条[\[［]删除[\]］]〔[^〕]*修订〕',t):
        return DROP,'原件为删除标记和修订记录，保留历史条号'
    if k=='2993710af86c':
        if j<34 and p<=4 and '.....' in t:
            return DROP,'国外政策汇编目录，点线连接标题与页码'
        return SIDE,'国外政策汇编，按所附境外文件分别建索引，保留原章节和注释'
    if k=='000cd02538c8':
        if j<26 and '.....' in t:
            return DROP,'附件4的合同目录，后面分通用与专用条件重新编号'
        return SIDE,'指南附件4合同示范文本，保留合同条件及表格上下文'
    if '监察员手册' in title or k in ('febbaab4a9da','7c045a9772ae','7a9db5b0b0c8'):
        return SIDE,'监察员手册的检查项目、规章引文或附表，按手册章节定位'
    if k in {'98eeb9c5cf9c','6da9482cf0f0','88fb52bbadf2','f1a0a74794b4'}:
        return SIDE,'咨询通告中的规章引用或对照表，保留原段和列名'
    if k in {'51767788f9b0','bb8d94627975','b2bb4dc00357'}:
        return SIDE,{'51767788f9b0':'指南附录C摘录，需链接至被引法律',
                    'bb8d94627975':'数据治理案例中的职责清单，保留案例名和分组',
                    'b2bb4dc00357':'处理办法中的法规援引或所附法规摘录，需恢复引文所属文件'}[k]
    if k=='a56a98eba507' and j>=47:
        return SIDE,'协议范本从第16页另起第一条，保留协议条款'
    if k=='99344ab7042d' and j>=50:
        return SIDE,'第18页评估办法为独立附件，另起第一条'
    if k=='8bd1df88dd8a' and j>=9:
        return SIDE,'第4页起属于附件1培训大纲，另起第一条'
    if k=='cefe2551f636' and p>=211 and '附录' in r['heading_path'] and t.startswith('第29.'):
        return SIDE,'第27部附录列举的第29部条款，保留附录层级'
    if k=='78dd3be2ad46' and t.startswith('第29.803条要求的应急撤离演示准则'):
        if p==4:
            return DROP,'附录D的标题索引，原附录从第277页开始'
        if p==277:
            return SIDE,'附录D标题引用第29.803条，须保留演示准则内容'
    if k in ('767e387cb649','7dd1e92dd6c1') and p<=8 and '......' in t:
        return DROP,'正文之前的条目索引，点线后为页码'
    if re.fullmatch(r'第[\d.]+条[\[【（(]备用[\]】）)]',tag(t)):
        return DROP,'原件明确标有备用，保留条号占位'
    if r['section']=='BZGF' and k=='e4074fc12c5e':
        return SIDE,'专用条件内引用第25.841条，原提取有乱码，不作独立条文或精确引文'
    return None


# Only split at the last sentence or revision note, with a short chapter heading.
NEXT = re.compile(r'(?<=[。．.〕］\]])\s*[A-ZＡ-Ｚ]\s*(?:章|分部)\s*[\u4e00-\u9fff、（）A-Za-z0-9：:\s\-]{1,40}$')
REV = re.compile(r'(?<=[。．.])[\[〔［](?:(?:中国民用航空总局|交通运输部|中国民用航空局)?\d{4}年\d{1,2}月\d{1,2}日第[一二三四五六七八九十]+次修订[，,]?)+[\]〕］]$')


def prepare(r):
    text, k = r['body_text'], key(r)
    reasons = []
    if r.get('fix9'):
        chars = list(text)
        for pos in r['fix9']:
            assert chars[pos]=='９'
            chars[pos]='，'
        text = ''.join(chars)
        reasons.append('按第二轮内嵌字体记录恢复逗号')
    if k=='767e387cb649':
        subtitles = ('其它飞行要求','地面载荷','应急着陆情况','疲劳评定','操纵面','起落架','浮筒和船体',
                     '载人和装货设施','冷却','排气系统','动力装置的操纵器件和附件','动力装置的防火',
                     '安全设备','使用限制','飞机飞行手册')
        if norm(text).rsplit('。',1)[-1] in subtitles and '。' in text:
            reasons.append('分出句号后的分组标题「'+norm(text).rsplit('。',1)[-1]+'」')
            text = text[:text.rindex('。')+1]
        m = re.search(r'(?<=〕)(性能|操纵性和机动性|配平|稳定性|失速|地面和水面操纵特性|飞行载荷|飞行机动和突风情况|补充情况|操纵面和操纵系统载荷|水载荷|闪电防护|操纵系统|应急设施|通风和加温|增压|防火|其它|燃油系统|燃油系统部件|滑油系统|进气系统|仪表：安装|灯|其它设备|标记和标牌|H分部电气线路互联系统\(EWIS\))$',norm(text))
        if m:
            reasons.append('分出修订日期后的分组标题「'+m.group()+'」')
            text = text[:text.rindex('〕')+1]
    m = NEXT.search(text)
    if m and r['section']=='MHGZ':
        reasons.append('分离后续章名「'+norm(m.group())+'」')
        text = text[:m.start()].rstrip()
    if k=='99344ab7042d' and r['index']==49 and '\n附件：' in text:
        text = text.split('\n附件：')[0].rstrip()
        reasons.append('分出下一页的评估办法附件标题')
    if k=='8bd1df88dd8a' and r['index']==8 and '附件' in text:
        text = text.split('附件')[0].rstrip()
        reasons.append('分出培训大纲等附件清单')
    if k=='f4069669f6a4' and r['label']=='第二十六条' and '分送' in text:
        text = text.split('分送')[0].rstrip()
        reasons.append('分离分送名单与印发记录')
    if REV.search(norm(text)):
        reasons.append('正文句号后是修订日期，原样保留')
    return text, reasons


def complete(t):
    return bool(is_clean(t) and (TRAIL.search(norm(t)) or REV.search(norm(t))))


def third(todo, records):
    targets = {x['单元ID']:x for x in todo}
    assert len(targets)==len(todo)==2039
    docs, groups = defaultdict(list),defaultdict(list)
    old = set()
    for folder,name in ((OUT,'试抽取'),(SECOND,'补充试抽取')):
        with (folder/(name+'.jsonl')).open(encoding='utf8') as f:
            for x in map(json.loads,f):
                old.add((x['source_id'],tag(x['label'])))
    earlier = {x['单元ID']:x for x in csv_rows(SECOND,'逐条复核')}
    glyphs = defaultdict(dict)
    for x in csv_rows(SECOND,'字形证据'):
        glyphs[x['单元ID']][int(x['原文偏移'])]=x['判读结果']
    for uid,r in records.items():
        doc = docs[r['doc_version_id']]
        r['index'] = len(doc)
        r['key'] = (r['source_id'],tag(r['label']))
        doc.append(r)
        if earlier.get(uid,{}).get('复核分流')!='排除重复结构':
            groups[r['key']].append(r)
    items = {}
    for uid,q in targets.items():
        r = records[uid]
        assert r['body_sha256']==q['原文哈希'] and r['file_sha256']==q['文件哈希']
        assert r['catalog_status']=='有效' and r['review_status']=='pending'
        r['flags3'] = set(q['原复核信号'].split('、'))
        if glyphs[uid] and set(glyphs[uid].values())=={'，'}:
            r['fix9'] = sorted(glyphs[uid])
        r['text'], r['notes'] = prepare(r)
        r['peers'] = [x for x in groups[r['key']] if x['unit_id']!=uid]
        items[uid] = r
    decisions = {}
    used = set(old)

    def decide(r,status,why,peer=None,body=None,join=False):
        uid = r['unit_id']
        assert uid not in decisions
        if status==PASS:
            assert r['key'] not in used and body and complete(body),uid
            used.add(r['key'])
            r.update(proposed=body,change=why if body!=r['body_text'] else '',
                     joined=[peer['unit_id']] if join else [],
                     alternates=[peer['unit_id']] if peer and not join else [])
        decisions[uid] = (status,why,peer['unit_id'] if peer else '')

    for r in items.values():
        route = category(r)
        if route:
            decide(r,*route)
            continue
        v = visual(r)
        if v:
            why = '对照原页逐条恢复乱码和漏字，合并排版空白'
            if key(r)=='8524446b6601' and r['label']=='第十六条':
                why+='，剥离第9页起的编写说明'
            decide(r,PASS,why,body=v)

    # Specific boundaries checked in the frozen source blocks.
    ends = {'c3c3deecee27:U00046':'起施行。','d2ac9ad34113:U00034':'同时废止。',
            '866039dccea0:U00044':'以本实施细则为准。','13877357b6c2:U00038':'同时废止。',
            'c1e80bff162a:U00042':'起施行。','6ef6e5cc818b:U00025':'同时废止。'}
    for uid,r in items.items():
        if uid in decisions:
            continue
        k = uid[-19:]
        if k in ends:
            t = r['body_text']
            marker = ends[k]
            assert marker in t and t.index(marker)<180
            main = t[:t.index(marker)+len(marker)]
            assert '起施行' in norm(main) or '起实施' in norm(main)
            decide(r,PASS,'分离末条后的术语、附录或数据表，正文中的日期照原件保留',body=main)
        elif k=='bb0fdd89dae5:U00031':
            decide(r,SIDE,'正文明确依赖表1累计扣分值与暂停资格对应关系，需连表解析')
        elif k in ('942129250a6b:U00034','d78dfd236905:U00020'):
            assert set(glyphs[uid].values())=={'原页确认数字９'}
            decide(r,PASS,'原页确认９为分值或条号，按原文保留',body=r['body_text'])
        elif r['flags3']=={'疑似目录'} and complete(r['text']) and not r['peers']:
            if re.search('(?:时分—|[ABC]”|RRC”|RRC”,|RRC”，|差距)……|……[）)]字样',norm(r['text'])):
                decide(r,PASS,'省略号位于示例或正文句中，后面没有目录页码',body=r['text'])
    for doc in docs.values():
        if key(doc[0])=='81e3a25cb7a6':
            indexed = {x['unit_id'][-6:]:x for x in doc}
            for a,b,c,d in [('U00120','U00121','U00122','U00138'),('U00151','U00152','U00153','U00139')]:
                r,s,n,actual = [indexed[x] for x in (a,b,c,d)]
                assert s['label']==actual['label'] and number(n['label'])==number(r['label'])+1
                assert norm(r['text']).endswith(('本法','条、')) and '有关赔偿责任' in norm(s['text'])[:20]
                why = '同页续行为引用，合并后前后条号连续，另有独立的'+s['label']
                decide(r,PASS,why,s,r['text']+s['text'],True)
                decide(s,'引文回接',why,r)
                decide(n,PASS,'排除前一条内部的引用后编号连续',body=n['text'])
        if 'rebuilt' not in doc[0]:
            continue
        for n in range(100,601,100):
            for j in [n,n+10]:
                x = doc[0]['rebuilt'][j-1]
                r = next(s for s in doc if s['label']==x['label'])
                assert r['unit_id'] in items and r['body_text'].startswith(x['body_text'])
                decide(r,PASS,'按原页圆圈零恢复第%d到%d条的连续边界'%(n,n+10),body=x['body_text'])
        final = doc[-1]
        assert final['label']=='第六百四十九条' and '同时废止.' in final['body_text']
        t = final['body_text'].split('同时废止.',1)[0]+'同时废止.'
        assert norm(final['body_text'][len(t):]).startswith('附件１定义')
        decide(final,PASS,'施行信息至同时废止结束，分出附件１定义及后续附件',body=t)
        for n in [224,232]:
            r = next(s for s in doc if s['label']==doc[0]['rebuilt'][n-1]['label'])
            why = '前后条号连续，前条已完句，独立起条' if n==224 else '第78页原图确认为９分钟'
            assert r['unit_id'] in items and r['body_text']==doc[0]['rebuilt'][n-1]['body_text']
            decide(r,PASS,why,body=r['text'])

    # Page break within a cross-reference. Both carriers must support the join.
    for uid,r in items.items():
        if key(r)!='553061f60e86' or tag(r['label'])!='第23.2560条':
            continue
        s = docs[r['doc_version_id']][r['index']+1]
        peer = next(x for x in r['peers'] if x['engine']=='lxml')
        merged = r['text']+s['text']
        if canon(merged)==canon(peer['text']) and complete(merged):
            why='第23.2555条(e)款是条内引用，两段合并后与网页同文'
            decide(r,PASS,why,s,merged,True)
            r['alternates']=[peer['unit_id']]
            decide(s,'引文回接',why,r)
            decide(peer,COPY,why,r)

    # Match two carriers only within a publication. Do not hide differing text.
    for uid,r in items.items():
        if uid in decisions or r['key'] in used:
            continue
        live = [p for p in r['peers'] if decisions.get(p['unit_id'],[''])[0]!='引文回接']
        if len(live)!=1:
            continue
        s = live[0]
        if s['unit_id'] not in items or s['unit_id'] in decisions or s['doc_version_id']==r['doc_version_id']:
            continue
        pdf,other = sorted([r,s],key=lambda x:x['engine']!='pymupdf')
        a,b = pdf['text'],other['text']
        diff = note_diff(a,b)
        r['diff'] = s['diff'] = diff
        if canon(a)==canon(b) and complete(a) and complete(b) and len(norm(a))>len(tag(pdf['label']))+8:
            if (r['flags3']|s['flags3'])-{'载体内重号','同来源同条号异文','末尾待看','跨五页及以上','全角９疑点'}:
                continue
            why = '；'.join([diff,*pdf['notes']])
            decide(pdf,PASS,why,other,a)
            decide(other,COPY,why,pdf)
        elif pdf['engine']=='pymupdf' and other['engine']=='lxml' and complete(a) and len(norm(a))>len(tag(pdf['label']))+15:
            # Require missing text to be found next to the HTML fragment as well.
            fragment = canon(b)
            context = canon(other.get('window',other['before']+other['body_text']+other['after']))
            full = canon(a)[len(canon(pdf['label'])):]
            if (full in context.replace(canon(other['label']),'') and len(full)>15 and
                not pdf['flags3']-{'同来源同条号异文'} and
                (fragment==canon(pdf['label']) or canon(a).startswith(fragment)
                 or full.endswith(fragment[len(canon(other['label'])):]))):
                why='网页相邻块可连读出PDF完整正文，按PDF恢复错位边界'
                decide(pdf,PASS,why,other,a)
                decide(other,COPY,why,pdf)
                continue
            if (fragment==canon(other['label']) and canon(a) in context
                    and not pdf['flags3']-{'同来源同条号异文'}):
                why='网页仅有条号，邻块与PDF完整条文逐字对应'
                decide(pdf,PASS,why,other,a)
                decide(other,COPY,why,pdf)
    # Resolve embedded article citations split into a new unit. An independent
    # occurrence of the cited heading must exist outside the two-row pair.
    for uid,r in items.items():
        if uid in decisions or r['key'] in used or r['section']!='MHGZ':
            continue
        doc, j = docs[r['doc_version_id']], r['index']
        if j+1>=len(doc) or not re.search(r'(?:本(?:规定|规则|办法|规章|部)|第[\d.．]+条[、和])$',norm(r['text'])):
            continue
        s = doc[j+1]
        if s['unit_id'] not in items or s['unit_id'] in decisions or r['key']==s['key']:
            continue
        if int(s['unit_id'].split(':U')[-1])-int(uid.split(':U')[-1])!=1:
            continue
        if not any(x['doc_version_id']==s['doc_version_id'] and x['unit_id']!=s['unit_id']
                   and x['page_start'] and x['page_start']>4 for x in s['peers']):
            continue
        if (r['flags3']|s['flags3'])-{'载体内重号','末尾待看','疑似引文起头'}:
            continue
        if r['peers'] or r['heading_path']!=s['heading_path']:
            continue
        rest = tag(s['text'])[len(tag(s['label'])):]
        if not re.match(r'(?:\([a-z0-9一二三四五六七八九十]+\)|的|至第|要求的|适用于重心|\(除\(|和第|、第|所|规定)',rest):
            continue
        joined = r['text']+s['text']
        if complete(joined) and len(joined)<2600:
            why = '前条末尾为'+norm(r['text'])[-3:]+'，紧邻的'+s['label']+'为引用，同文件另有该条号'
            decide(r,PASS,'，'.join([why,*s['notes']]),s,joined,True)
            decide(s,'引文回接',why,r)

    for uid,r in items.items():
        if uid in decisions or r['key'] in used:
            continue
        k,j = key(r),r['index']
        t,flags = r['text'],r['flags3'].copy()
        notes = r['notes'].copy()
        peers = [s for s in r['peers'] if decisions.get(s['unit_id'],[''])[0] not in
                 {DROP,SIDE,'引文回接'}]
        if peers or not complete(t) or len(norm(t))<=len(tag(r['label']))+8:
            continue
        if '载体内重号' in flags:
            if not r['peers'] and not any(x.get('关联单元ID')==uid and x['复核分流']=='排除重复结构' for x in earlier.values()):
                continue
            notes.append('同号项已定位为目录、附件或条内引文')
            flags.remove('载体内重号')
        if r.get('fix9'):
            flags.discard('全角９疑点')
        if '末尾待看' in flags and notes:
            flags.remove('末尾待看')
        if k in ('a56a98eba507','99344ab7042d','8bd1df88dd8a'):
            stop = {'a56a98eba507':47,'99344ab7042d':50,'8bd1df88dd8a':9}[k]
            if j==stop-1 and number(r['label'])==stop:
                flags.discard('整条号回退或重启')
                if k=='99344ab7042d' and '附件：' not in t:
                    flags.discard('疑似混入附件')
                notes.append('正文结束后另起附件编号')
            if k=='8bd1df88dd8a' and j in (4,8):
                flags.discard('疑似混入附件')
                notes.append('培训附件另起，正文中的附件编号按引用保留')
        if not flags and notes and r['flags3']!={'全角９疑点'}:
            decide(r,PASS,'，'.join(notes),body=t)
    return items,decisions,docs,groups


def pending(r,doc):
    t = norm(r['body_text'])
    j = r['index']
    f = r['flags3']
    if r.get('diff') and r['diff'].startswith('规范化后'):
        return r['diff']+'，需确认差异是否影响正文'
    if '跨过乱码页' in f or '异常字符' in f or not is_clean(t):
        return '核对原页字形或公式，当前文字含疑似缺字或错误编码'
    if '同来源同条号异文' in f:
        return '同条号在多个载体出现，正文范围不一致'
    if '全角９疑点' in f and not r.get('fix9'):
        return '全角数字缺少唯一字形映射，保留原文与相邻块'
    if '疑似混入附件' in f or '疑似混入说明' in f or '附表' in t or '编写说明' in t:
        return '确认正文与附件、说明或表格的实际分界'
    if '载体内重号' in f:
        return '同号正文与所引条款尚未分开，检查关联单元与前后行'
    if '整条号跳跃' in f or '整条号回退或重启' in f:
        a = doc[j-1]['label'] if j else '起始'
        b = doc[j+1]['label'] if j+1<len(doc) else '末尾'
        return '候选前后条号为'+a+'、'+b+'，核实跳号或编号重启位置'
    if '跨五页及以上' in f or '超长' in f:
        return '长段跨页或超过长度阈值，逐页核对是否混入表格、公式和其他条款'
    if '疑似目录' in f:
        return '区分目录引导点与句中的省略号'
    return '核对「'+t[-20:]+'」与下一块间的断行、标题或表格边界'


def run(out):
    if not __debug__:
        raise RuntimeError('Assertions are required')
    todo = csv_rows(SECOND,'继续核查')
    records, nfiles = read_snapshot(todo)
    items, decisions, docs, groups = third(todo,records)
    export(out,todo,records,nfiles,items,decisions,docs)


def export(out,todo,records,nfiles,items,decisions,docs):
    mapped = {uid:k for k,uid in json.loads((BASE/'sample-check.json').read_bytes()).items()}
    detail,extra,changes,missing,conflicts = [],[],[],[],[]
    for uid,r in items.items():
        doc = docs[r['doc_version_id']]
        if uid not in decisions:
            decisions[uid]=(MORE,pending(r,doc),'|'.join(x['unit_id'] for x in r['peers']))
        status,why,peer = decisions[uid]
        if status==MORE and r.get('diff','').startswith('规范化后'):
            other = r['peers'][0]
            if uid<other['unit_id']:
                pair = sorted([r,other],key=lambda x:x['engine']!='pymupdf')
                conflicts.append(dict(title=r['title'],label=r['label'],source_id=r['source_id'],
                                      difference=note_diff(*[p['text'] for p in pair]),
                                      evidence=[{k:p[k] for k in ('unit_id','path','file_sha256','url','page_start',
                                                                  'page_end','body_text','body_sha256')} for p in pair]))
        if status==PASS:
            x = make_trial(r,mapped)
            x['third_check'] = why
            if r['joined']:
                x['page_end'] = records[peer]['page_end']
            elif key(r)=='8524446b6601' and r['label']=='第十六条':
                x['page_end']=8
            elif key(r)=='5ce5140fa23a' and number(r['label'])!=649:
                x['page_end']=doc[0]['rebuilt'][number(r['label'])-1]['page_end']
            elif x['body_text']!=r['body_text'] and key(r) not in ('5bf49755002f','8524446b6601'):
                x['page_end']=next(p for hi,p in r['pages'] if hi>=len(x['body_text']))
            extra.append(x)
            if x['body_text']!=r['body_text']:
                changes.append(dict(unit_id=uid,reason=why,source_unit_ids=x['source_unit_ids'],
                                    original=r['body_text'],proposed=x['body_text'],
                                    source_sha256=r['body_sha256'],proposed_sha256=x['body_sha256']))
        detail.append([uid,status,why,r['title'],r['label'],r['page_start'],r['page_end'],peer,
                       '、'.join(sorted(r['flags3'])),r.get('diff',''),r['before'],norm(r['body_text'])[:60],
                       norm(r['body_text'])[-60:],r['after'],r['url'],r['source_id'],r['body_sha256'],r['file_sha256']])
    for doc in docs.values():
        h = doc[0]
        for j,x in enumerate(h.get('rebuilt',[]),1):
            if '○' not in x['label']:
                continue
            assert complete(x['body_text'])
            missing.append(dict(x,ordinal=j,source_id=h['source_id'],doc_version_id=h['doc_version_id'],
                            title=h['title'],file_sha256=h['file_sha256'],path=h['path'],url=h['url'],
                            review_status='pending',candidate_id=h['doc_version_id']+f':recovered-{j}'))
    assert len(missing)==54
    summary = Counter(x[1] for x in detail)
    assert len(detail)==sum(summary.values())==2039 and len(extra)==summary[PASS]
    stats = dict(输入行数=len(detail),核对文件数=nfiles,涉及来源数=len({x['source_id'] for x in items.values()}),
                 结果=dict(summary),正文有变动=len(changes),单列找回条文=len(missing),异文对数=len(conflicts),
                 前两轮试抽取=17298,三轮试抽取合计=17298+len(extra))
    out.mkdir(exist_ok=True,parents=True)
    header = '单元ID|复核分流|判断依据或疑点|文件名|条号|PDF起页|PDF止页|关联单元ID|原复核信号|载体比较|前文|原条开头|原条末尾|后文|原件链接|来源ID|原文哈希|文件哈希'
    write_csv(out/'逐条复核.csv',header,detail)
    write_csv(out/'证据不足.csv',header,[x for x in detail if x[1]==MORE])
    for name,seq in [('补充试抽取',extra),('修正对照',changes),('圆圈零漏切条文',missing),('同源异文对照',conflicts)]:
        with (out/(name+'.jsonl')).open('w',encoding='utf8',newline='\n') as f:
            for x in seq:
                print(json.dumps(x,ensure_ascii=False),file=f)
    report = json.dumps(stats,ensure_ascii=False,indent=2)
    (out/'复核报告.json').write_text(report+'\n',encoding='utf8',newline='\n')
    print(report)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=THIRD)
    run(parser.parse_args().out)
