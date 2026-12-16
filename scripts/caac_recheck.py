"""Second pass on the frozen 2026-12-15 effective-catalog review queue."""
import argparse
import csv
import gzip
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from caac_quality import (BASE, OUT, TRAIL, check_originals, digest, make_trial,
                          norm, safe_csv, signals, tag)

import pymupdf as fitz


def decode_page(page):
    """Key by the same rounded line box and raw text as caac_extract."""
    by_name = defaultdict(list)
    for xref, ext, _, name, *_ in page.get_fonts(full=True):
        by_name[name.split('+')[-1]].append((xref, ext))
    lookup = defaultdict(list)
    for s in page.get_texttrace():
        for code, gid, pos, box in s['chars']:
            if code == ord('９'):
                lookup[s['font']].append((pos, gid))
    maps = {}
    groups = defaultdict(list)
    for b in page.get_text('dict', flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
        for line in b.get('lines', []):
            raw = ''.join(s['text'] for s in line['spans']).strip()
            if '９' not in raw:
                continue
            result = []
            for s in line['spans']:
                n = s['text'].count('９')
                if not n:
                    continue
                name = s['font']
                if name not in maps:
                    glyphs = {}
                    refs = set(by_name[name])
                    if len(refs) == 1:
                        ref, ext = next(iter(refs))
                        if ext == 'ttf':
                            data = page.parent.extract_font(ref)[3]
                            if data:
                                ft = fitz.Font(fontbuffer=data)
                                for ch in '，９':
                                    gid = ft.has_glyph(ord(ch), fallback=False)
                                    if gid:
                                        glyphs.setdefault(gid, []).append(ch)
                    maps[name] = glyphs
                area = fitz.Rect(s['bbox']) + (-.25, -.25, .25, .25)
                hits = [gid for pt, gid in lookup[name] if fitz.Point(pt) in area]
                if len(hits) != n:
                    hits = [None]*n
                for gid in hits:
                    choices = maps[name].get(gid, [])
                    result.append((name, gid, choices[0] if len(choices)==1 else '?'))
            key = (tuple(round(x, 1) for x in line['bbox']), raw)
            groups[key].append(result)
    return {key: v[0] for key,v in groups.items() if len(v)==1}


def read_nines(doc, records, blocks):
    cache = {}
    for r in records:
        entries = []
        for i, lo, hi in json.loads(r['spans']):
            offsets = [lo+m.start() for m in re.finditer('９', r['body_text'][lo:hi])]
            if not offsets:
                continue
            pg, box, raw = blocks[i]
            if pg not in cache:
                cache[pg] = decode_page(doc[pg-1])
            hits = cache[pg].get((tuple(box), raw), [])
            if len(hits) != len(offsets):
                hits = [('?', None, '?')]*len(offsets)
            entries += [(off, pg, i, *hit) for off, hit in zip(offsets,hits)]
        assert len(entries) == r['body_text'].count('９')
        yield r['unit_id'], entries


# These decisions are specific to this snapshot. Do not generalize by prefix.
ADVISORIES = {'AC-25-AA-2023-03', 'AC-29-AA-2025-01R1', 'AC-21-AA-2014-36',
              'AC-27-AA-2025-01R1', 'AC-33-AA-2024-01R1'}
# Document suffix -> number of headings preceding the repeated sequence.
CONTENTS = {'553061f60e86': 72, 'b41c885ed0e7': 44, '6a5d009dab7e': 39,
            '991c946c209b': 35, '26cb79abbb72': 35, '3c7ff5a9a795': 28,
            'eba5471f97b2': 23, '1b9b1857b382': 20}
# Visual checks on the original PDF crops. These are genuine numerals.
DIGITS = {
    '942129250a6b:U00034': (13, '累计扣分达到９分（含９分）'),
    'd78dfd236905:U00020': (5, '第９条附件所列部门'),
    '6ef6e5cc818b:U00025': (6, '２０２１年９月１日'),
    '5ce5140fa23a:U00338': (78, '马赫,为９分'),
}
REVISION = re.compile(
    r'\n[〔［](?:中国民用航空总局|交通运输部)?\s*\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日'
    r'\s*第[一二三四五六七八九十]+次修订[〕］]$')
PASS = '补充试抽取'
ROUTE = '另按原结构处理'
EXCLUDE = '排除重复结构'
HOLD = '继续核查'


def structural(doc, b):
    """Identify TOC sequences and overprinted empty labels using original blocks."""
    key = doc[0]['doc_version_id'].split(':')[-1]
    start = doc[0]['first_block']
    intro = norm(''.join(x[2] for x in b[:start]))
    if key in CONTENTS:
        n = CONTENTS[key]
        assert '目录' in intro and doc[0]['label'] == doc[n]['label']
        it = iter(doc[n:])
        for entry in doc[:n]:
            body = next(x for x in it if tag(x['label']) == tag(entry['label']))
            entry['toc'] = body['unit_id']
            body['heading'] = entry['unit_id']
    if key == '5bf49755002f':
        for i in range(0, len(doc), 4):
            group = doc[i:i+4]
            assert len({r['label'] for r in group}) == 1 and group[3]['length']
            pg, box, _ = b[group[3]['first_block']]
            for r in group[:3]:
                p, xy, _ = b[r['first_block']]
                if (not r['length'] and p == pg and abs(xy[0]-box[0]) < 1
                        and abs(xy[3]-box[3]) < 3):
                    r['overprint'] = group[3]['unit_id']
            group[3]['damaged'] = True
    if doc[0]['catalog_code'] in ADVISORIES:
        assert '咨询通告' in intro and doc[0]['catalog_code'] in intro
        for r in doc:
            if re.fullmatch(r'第\d+\.\d+条', tag(r['label'])):
                r['special'] = '原件封面为咨询通告，带部号条号按引用、解释或索引保留，不能直接充当被引规章原文'
    if key == 'eb4f5391dd72':
        assert '规章对应条款' in intro
        for r in doc:
            if 13 <= r['page_start'] <= 20 and re.search('P[OM]I',r['compact']):
                r['special'] = '规章对应条款表，含 POI 或 PMI，回表保留对应关系及表后注释'
    if key == 'f1a0a74794b4':
        i = doc[1]['first_block']
        assert '适用性TCSTCCTSOAPMAMDA' in norm(''.join(x[2] for x in b[i-10:i]))
        for r in doc[1:]:
            if 52 <= r['page_start'] <= 59 and re.search('[是否]{5}',r['compact']):
                r['special'] = '适用性表，须按 TC、STC、CTSOA、PMA、MDA 恢复各列及上下文'
    for r in doc:
        i = r['first_block']
        r['before'] = norm(b[i-1][2])[-45:] if i else ''
        r['after'] = norm(b[r['last_block']+1][2])[:45] if r['last_block']+1 < len(b) else ''
        if r['section'] == 'BZGF':
            if 'CCAR-21' in tag(r['before']) and tag(r['label']).startswith('第21.'):
                r['special'] = '上一行引出 CCAR-21，此处续接被引条号，按标准内引用处理'
            elif r['unit_id'].endswith('19e48280c051:U00138') and r['before'].endswith('第一或'):
                r['special'] = '原句为“第一或第二条计曲线”，计数词被误切'
            elif r['unit_id'].endswith('e46aae572488:U00002') and '适用于乘客座椅' in r['compact']:
                r['special'] = '文件在解释第25.562条的适用范围，按引用保留'


def classify(r, group):
    uid = r['unit_id']
    text = r['body_text']
    flags = set(r['qa'].split('、'))
    live = [x for x in group if not x.get('toc') and not x.get('overprint')]
    reasons = []
    if r.get('toc'):
        return EXCLUDE, '目录之后同组条号按顺序重现，保留目录定位', r['toc']
    if r.get('overprint'):
        return EXCLUDE, '同页同一位置连续四次同号，此行为重复空标签，带正文的一行须重读', r['overprint']
    if r.get('damaged'):
        return HOLD, '同页条号重复且文字存在异体乱码，需按页重新识别', ''
    if r.get('special'):
        return ROUTE, r['special'], ''
    if '载体内重号' in flags:
        if len(live) == 1 and r.get('heading'):
            heading = next(x for x in group if x['unit_id'] == r['heading'])
            title = tag(heading['body_text']).removeprefix(tag(heading['label']))
            title = re.split(r'(?:\d|…|\.{3}|\(|[A-Z]章)',title)[0]
            if len(title) >= 2 and tag(text).startswith(tag(r['label'])+title) and r['length']>len(title)+5:
                flags.remove('载体内重号')
                reasons.append('目录标题与正文开头吻合，排除目录后同来源仅一条')
        elif len({x['doc_version_id'] for x in live}) == len(live) > 1:
            reasons.append('排除目录后尚有多个载体，需对齐全文')
    if '全角９疑点' in flags:
        desc = uid[-19:]
        hits = r.get('nines', [])
        if desc in DIGITS:
            pg, snippet = DIGITS[desc]
            assert snippet in norm(text) and hits and all(x[1]==pg for x in hits)
            assert len(hits)==snippet.count('９')
            flags.remove('全角９疑点')
            reasons.append('原页图像确认数字，保留'+snippet)
            if desc.startswith('6ef6e5cc818b'):
                flags.add('施行条后混入其他内容')
        elif hits and all(hit[-1]=='，' and hit[3]=='GW-E-BX' for hit in hits):
            t = list(text)
            for pos, *_ in hits:
                assert t[pos]=='９'
                t[pos]='，'
            text = ''.join(t)
            flags.remove('全角９疑点')
            reasons.append(f'内嵌字体与页面字形编号一致，恢复{len(hits)}处逗号')
    m = REVISION.search(text)
    if m and '末尾待看' in flags and TRAIL.search(text[:m.start()].rstrip()):
        reasons.append('正文已完句，另行修订日期原样保留')
        flags.remove('末尾待看')
    if not flags:
        probe = dict(r, body_text=text, compact=norm(text), issues=set())
        signals(probe)
        flags.update(probe['issues']-({'末尾待看'} if m else set()))
        if re.search(r'\n(?:附|表[一二1１])|起施行。.{30,}|[\U000f0000-\U0010ffff]',text,re.S):
            flags.add('检查尾部或异常字形')
        if len(live)!=1:
            flags.add('同号尚未唯一定位')
        if re.search('[Ѐ-ӿࠀ-࿿Ⱦ]',text):
            flags.add('疑似混入其他字母')
    if flags:
        if '跨过乱码页' in flags or '异常字符' in flags or re.search('[Ѐ-ӿࠀ-࿿Ⱦ]',text):
            step = '重读原页并校验文字'
        elif '修改文字' in flags:
            step = '区分修订指令与被修改条文'
        elif '同来源同条号异文' in flags or '跨载体边界分歧' in flags:
            step = '逐段对齐网页和附件'
        elif '载体内重号' in flags or '疑似引文起头' in flags:
            step = '区分正文、引用和附表'
        else:
            step = '回查前后原文及分段位置'
        reasons.append(step+'（'+'、'.join(sorted(flags))+'）')
        return HOLD, '。'.join(reasons), r.get('heading','')
    assert reasons
    r.update(proposed=text, joined=[], change='字体逗号校正' if text!=r['body_text'] else '')
    return PASS, '。'.join(reasons), r.get('heading','')


def load_inputs():
    with (OUT/'有效目录待复核.csv').open(encoding='utf-8-sig',newline='') as f:
        todo = list(csv.DictReader(f))
    pending = {x['单元ID']: x for x in todo}
    assert len(todo)==len(pending)==5121
    sources = sorted({x['来源ID'] for x in todo})
    verified, lookup, groups = {}, {}, defaultdict(list)
    with closing(sqlite3.connect((BASE/'corpus.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        for source in sources:
            docs = defaultdict(list)
            for row in db.execute("SELECT * FROM evidence WHERE kind='article' AND source_id=? ORDER BY unit_id",(source,)):
                r = dict(row)
                docs[r['doc_version_id']].append(r)
                groups[source,tag(r['label'])].append(r)
                if r['unit_id'] in pending:
                    x = pending[r['unit_id']]
                    assert (x['原文哈希'],x['来源ID'],x['目录状态'])==(r['body_sha256'],source,'有效')
                    assert r['catalog_status']=='有效' and r['review_status']=='pending'
                    r['qa'] = x['复核信号']
                    lookup[r['unit_id']] = r
            for doc in docs.values():
                check_originals(db, BASE, doc, verified)
                h = doc[0]
                with gzip.open(BASE/'blocks'/(h['file_sha256']+'.json.gz'),'rt',encoding='utf8') as f:
                    content = json.load(f)
                if h['member']:
                    content = next(x for x in content['members'] if x['member']==h['member'])
                b = content['blocks']
                structural(doc,b)
                need = [x for x in doc if '全角９疑点' in x.get('qa','') and x['engine']=='pymupdf']
                if need:
                    with fitz.open(BASE/h['path']) as pdf:
                        for uid, hits in read_nines(pdf,need,b):
                            lookup[uid]['nines'] = hits
    assert lookup.keys()==pending.keys()
    return [lookup[k] for k in pending], groups, len(verified)


def write_csv(path, header, items):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        out = csv.writer(f)
        out.writerow(header.split('|'))
        out.writerows([safe_csv(x) for x in row] for row in items)


def run(out):
    if not __debug__:
        raise RuntimeError('Assertions required')
    rows, groups, nfiles = load_inputs()
    mapped = {uid:key for key, uid in json.loads((BASE/'sample-check.json').read_bytes()).items()}
    with (OUT/'试抽取.jsonl').open(encoding='utf8') as f:
        old = {r['unit_id']:(r['source_id'],tag(r['label'])) for r in map(json.loads,f)}
    keys = set(old.values())
    records, extra, glyphs = [], [], []
    comma_count = 0
    for r in rows:
        uid = r['unit_id']
        key = r['source_id'], tag(r['label'])
        status, why, peer = classify(r,groups[key])
        if status==PASS:
            assert uid not in old and key not in keys
            keys.add(key)
            item = make_trial(r,mapped)
            item['second_check'] = why
            comma_count += item['body_text'].count('，') - r['body_text'].count('，')
            extra.append(item)
        for pos,pg,idx,font,gid,decoded in r.get('nines',[]):
            if uid[-19:] in DIGITS:
                decoded = '原页确认数字９'
            glyphs.append([uid,pg,idx,pos,font,gid,decoded,r['body_text'][max(0,pos-10):pos+11]])
        records.append([uid,status,why,r['title'],r['label'],r['page_start'],r['page_end'],r['qa'],
                        peer,r['before'],r['compact'][:60],r['compact'][-55:],r['after'],
                        r['url'],r['body_sha256'],r['file_sha256'],r['source_id']])
    counts = Counter(x[1] for x in records)
    report = dict(待查输入=len(rows),核对文件数=nfiles,复核结果=dict(counts),
                  补充依据=dict(Counter(x['second_check'].split('，')[0].split('恢复')[0]
                                      for x in extra)),
                  字形计数=dict(Counter(x[6] for x in glyphs)),
                  补充集改正逗号数=comma_count,
                  首轮试抽取=len(old),合计试抽取=len(old)+len(extra))
    assert counts[PASS]==len(extra) and sum(counts.values())==5121
    out.mkdir(parents=True,exist_ok=True)
    header = '单元ID|复核分流|判断依据或下一步|文件名|条号|PDF起页|PDF止页|原复核信号|关联单元ID|前一块末尾|本条开头|本条末尾|后一块开头|原件链接|原文哈希|文件哈希|来源ID'
    write_csv(out/'逐条复核.csv',header,records)
    write_csv(out/'继续核查.csv',header,[x for x in records if x[1]==HOLD])
    write_csv(out/'字形证据.csv','单元ID|PDF页|原块序号|原文偏移|字体|字形编号|判读结果|原文片段',glyphs)
    with (out/'补充试抽取.jsonl').open('w',encoding='utf8',newline='\n') as f:
        for x in extra:
            print(json.dumps(x,ensure_ascii=False),file=f)
    result = json.dumps(report,ensure_ascii=False,indent=2)
    (out/'复核报告.json').write_text(result+'\n',encoding='utf8',newline='\n')
    print(result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=BASE.parent/'recheck-2026-12-15')
    run(parser.parse_args().out)
