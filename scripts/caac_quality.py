"""Audit the 2026-12-15 article candidates without updating any corpus table.

Run with Python 3.12. Output is a derivative, never an authority on applicability.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing, ExitStack
from pathlib import Path

from caac_segment import AP_SHA, clean, chunks, digest

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/caac/2026-12-15"
OUT = BASE.parent / "quality-2026-12-15"
SPACE = re.compile(r"\s+")
NUM = "零〇一二三四五六七八九十百千万两"
CN_ART = re.compile(rf"^第([{NUM}0-9]+)条$")
TRAIL = re.compile(r"[。．.!！?？；;][”’）)\]】」》]*$")
EXTRA = re.compile(r"(?:^|\n|。)(?:附录|附件)(?:[一二三四五六七八九十A-Z0-9：:]|见|搜寻|[ \t])")
REFERENCE = re.compile(r"^(?:[、，,；;]|的|所称|所列|所述|所定|所指|至第|和第|或第|第[一二三四五六七八九十0-9]+款|中(?:的|规定)|规定的)")
SAMPLE = {
    'caac-mhgz-20151102_8466:F000:75a1ee770c61:U00039': 'third38',
    'caac-mhgz-20240313_223201:F001:51b8f078c64d:U00098': 'join21',
    'caac-flfg-20151029_2787:F000:76838a9f85c3:U00031': 'appendix',
    'caac-flfg-20151029_2787:F001:4559a8f75919:U00032': 'appendix',
    'caac-bzgf-20261109_232037:F001:c4de5f3f6697:U00003': 'reference',
}
SHORT = 'caac-mhgz-20151102_8487'
JOINED = 'caac-mhgz-20151102_8466:F001:8f2daf55d45c:U00002'


def norm(s):
    return SPACE.sub("", s)


def tag(label):
    return unicodedata.normalize("NFKC", norm(label))


def number(label):
    """Only consecutive whole article numbers. Decimal CCAR numbering can skip values."""
    match = CN_ART.fullmatch(tag(label))
    if not match:
        return None
    s = match[1]
    if s.isdecimal():
        return int(s)
    if any(c in s for c in '万两') or any(c.isdecimal() for c in s):
        return None
    digits = dict(zip("零一二三四五六七八九", range(10)))
    digits["〇"] = 0
    v = partial = 0
    for c in s:
        if c in digits:
            partial = partial * 10 + digits[c]
        else:
            v += (partial or 1) * {"十": 10, "百": 100, "千": 1000}[c]
            partial = 0
    return v + partial


def as_json(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def safe_csv(v):
    if isinstance(v, str) and v.startswith(('=', '+', '-', '@', '\t', '\r')):
        return "'" + v
    return v


def check_originals(db, base, records, verified):
    """Check each carrier once, then every block and chunk of each article."""
    header = records[0]
    file_id = header['file_sha256']
    path = (base / header['path']).resolve()
    assert path.is_relative_to((base / 'raw').resolve())
    if path not in verified:
        with path.open('rb') as f:
            assert hashlib.file_digest(f, 'sha256').hexdigest() == file_id, path
        verified[path] = file_id
    assert verified[path] == file_id
    with gzip.open(base / 'blocks' / (file_id + '.json.gz'), 'rt', encoding='utf8') as f:
        doc = json.load(f)
    if header['member']:
        doc = next(m for m in doc['members'] if m['member'] == header['member'])
    blocks = doc['blocks']
    for r in records:
        uid, text = r['unit_id'], r['body_text']
        assert r['file_sha256'] == file_id and digest(text) == r['body_sha256'], uid
        assert r['url'] and norm(text).startswith(norm(r['label'])), uid
        spans = json.loads(r['spans'])
        prev, stop = -1, 0
        for i, lo, hi in spans:
            assert prev < i < len(blocks) and stop <= lo < hi <= len(text), uid
            assert not text[stop:lo].strip(), uid
            page, loc, raw = blocks[i]
            expected = clean(raw)
            if file_id == AP_SHA and page in (11, 12):
                expected = expected.replace("９", "，")
            assert text[lo:hi] == expected, (uid, i)
            prev, stop = i, hi
        assert spans and stop == len(text)
        if r['engine'] == 'pymupdf':
            assert (blocks[spans[0][0]][0], blocks[spans[-1][0]][0]) == (r['page_start'], r['page_end']), uid
            assert 1 <= r['page_start'] <= r['page_end'] <= doc['pages'], uid
        r['block_count'] = len(spans)
        r['length'] = len(norm(text)) - len(norm(r['label']))
        r['compact'] = norm(text)
        r['issues'] = set()
        r['first_block'] = spans[0][0]
        r['last_block'] = spans[-1][0]
        r['n_chunks'] = 0
        end = 0
        for ch in db.execute("SELECT * FROM chunks WHERE parent_id=? ORDER BY chunk_id", (uid,)):
            a, b, l = ch['evidence_start'], ch['evidence_end'], ch['context_end']
            assert 0 <= l <= a < b <= len(text) and end <= a
            assert not text[max(l, end):a].strip(), (uid, 'chunk gap')
            assert ch['search_text'] == (text[:l] + '\n' if l else '') + text[a:b], uid
            end = b
            r['n_chunks'] += 1
        assert r['n_chunks'] and not text[end:].strip(), uid
        bad = set(doc.get('garbled', []))
        if r['page_start'] and bad.intersection(range(r['page_start'], r['page_end']+1)):
            r['issues'].add('跨过乱码页')
        if any(EXTRA.match(blocks[i][2].strip()) for i, _, _ in spans[1:]):
            r['issues'].add('疑似混入附件')


def link_adjacent(records, by_text):
    """Locate a 2:1 boundary disagreement. Text equality does not decide its direction."""
    hits = []
    for left, right in zip(records, records[1:]):
        if not adjacent(left, right):
            continue
        matches = by_text.get((left['label'], left['compact']+right['compact']), [])
        other = [r for r in matches if r['file_sha256'] != left['file_sha256']]
        if len(other) == 1:
            hits.append((left, right, other[0]))
    return hits


def adjacent(left, right):
    return left['doc_version_id'] == right['doc_version_id'] and (
        int(right['unit_id'].rsplit('U', 1)[1]) == int(left['unit_id'].rsplit('U', 1)[1]) + 1)


def signals(r):
    t = r['body_text']
    bare = r['compact'][len(norm(r['label'])):]
    flags = r['issues']
    if not bare:
        flags.add('仅条号')
        return
    if len(bare) <= 8 and not (r['source_id'] == SHORT and r['label'] == '第二十条' and bare == '批准书不可转让。'):
        flags.add('短文待看')
    if len(bare) > 2500:
        flags.add('超长')
    if re.search(r'[\ufffd\ue000-\uf8ff\x00-\x08\x0b-\x1f]', t):
        flags.add('异常字符')
    if re.search(r'[\u4e00-\u9fff]９[\u4e00-\u9fff]', bare):
        flags.add('全角９疑点')
    if re.search(r'…{2,}|\.{5,}|·{5,}', bare):
        flags.add('疑似目录')
    if not TRAIL.search(bare):
        flags.add('末尾待看')
    if REFERENCE.match(bare):
        flags.add('疑似引文起头')
    if EXTRA.search(t):
        flags.add('疑似混入附件')
    if re.search(r'\n附\s*\n|关于《[^《》\n]{2,65}》的(?:起草|修订|修改)?说明', t):
        flags.add('疑似混入说明')
    if re.search(r'修改为[：“]|改为[：“]|[一二三四五六七八九十]、(?:将|删去|增加)', bare):
        flags.add('修改文字')
    if r['section'] == 'BZGF':
        flags.add('标准内条号需辨别')
    if re.search(rf'。\s*第[{NUM}0-9.．]+\s*条[ \u3000]', t):
        flags.add('疑似并条')
    if r['page_start'] and r['page_end'] - r['page_start'] >= 4:
        flags.add('跨五页及以上')

def audit_source(records, db, base, verified, stats, fixes, gaps, pairs):
    """Produce proposed text and explicit links back to the untouched input."""
    by_doc, by_text = defaultdict(list), defaultdict(list)
    for r in records:
        by_doc[r['doc_version_id']].append(r)
        r.update(skip='', replacement='', change='', proposed=r['body_text'], joined=[])
    for doc in by_doc.values():
        check_originals(db, base, doc, verified)
        for r in doc:
            by_text[r['label'], r['compact']].append(r)
            signals(r)
    stats['documents'] += len(by_doc)
    stats['raw_repeated_groups'] += sum(sum(n > 1 for n in Counter(
        r['label'] for r in doc).values()) for doc in by_doc.values())
    stats['label_only'] += sum(not r['length'] for r in records)
    stats['raw_spacing'] += sum(not r['body_text'].startswith(r['label']) for r in records)

    def mark(row, action, target, why, others=(), new_text=None):
        assert not row['skip'] and not row['change']
        stats['edit_' + action] += 1
        old = row['body_text']
        if new_text is None:
            row['skip'] = action
            row['replacement'] = target['unit_id'] if target else ''
        else:
            row.update(change=action, proposed=new_text)
        fixes.append(dict(action=action, reason=why, source_id=row['source_id'],
                          catalog_status=row['catalog_status'], unit_id=row['unit_id'],
                          label=row['label'], url=row['url'], page=row['page_start'],
                          original_sha256=digest(old), original_text=old,
                          linked_ids=[x['unit_id'] for x in others],
                          use_instead=row['replacement'] or None, corrected_text=new_text,
                          corrected_sha256=digest(new_text) if new_text else None,
                          review_status='pending'))

    for doc in by_doc.values():
        for left, right, complete in link_adjacent(doc, by_text):
            assert all(not row['skip'] for row in [left, right, complete])
            assert left['compact'] + right['compact'] == complete['compact']
            stats['boundary_pairs'] += 1
            pair = [left['title'],left['catalog_status'],left['label'],right['label'],
                    left['body_text'][-60:],right['body_text'][:60],left['unit_id'],
                    right['unit_id'],complete['unit_id'],left['url'],complete['url']]
            if left['unit_id'] == 'caac-mhgz-20151102_8471:F001:7f3efcdd837a:U00055':
                assert (left['label'],right['label'],right['page_start']) == ('第五十四条','第五十五条',14)
                mark(complete, '并条改用分条', left, 'PDF 第 14 页另起第五十五条，网页一行跨两条，两个目标均需保留', [left,right])
                complete['replacement'] += '|' + right['unit_id']
                fixes[-1]['use_instead'] = complete['replacement']
                pairs.append(['保留两条']+pair)
                continue
            # Give precedence to explicit citation cues. Do not alter historical pairs,
            # consecutive articles, or references inside an appended explanation.
            x, y = number(left['label']), number(right['label'])
            citation = re.search(r'(?:本规定|条[和、]|》)$',left['compact'])
            if (left['catalog_status']!='有效' or not citation or x is None or y is None
                    or y == x+1 or '疑似混入说明' in complete['issues'] or len(complete['compact'])>2500):
                for part in (left,right,complete):
                    part['issues'].add('跨载体边界分歧')
                stats['boundary_deferred'] += 1
                pairs.append(['历史分存' if left['catalog_status']!='有效' else '暂缓判断']+pair)
                continue
            pairs.append(['另取完整条文']+pair)
            mark(left, '改用完整载体', complete, '本行及下一行去空白后与同来源另一文件的完整条文相同', [right, complete])
            mark(right, '续句回接', complete, '续句由相邻条文和另一载体共同定位', [left, complete])
        for index, r in enumerate(doc):
            item = SAMPLE.get(r['unit_id'])
            if item == 'third38':
                peer = next(x for x in records if x['unit_id'].endswith(':8f2daf55d45c:U00041'))
                assert not r['length'] and peer['label'] == r['label'] and peer['page_start'] == 11
                assert '从其规定。' in peer['body_text']
                mark(r, '空条另取原件', peer, '网页正文错排在章名后，PDF 第 11 页可定位第三十八条', [peer])
            elif item == 'join21':
                right = doc[index+1]
                assert adjacent(r, right) and r['body_text'].endswith('应当建立符合')
                assert right['compact'] == '第21.137条的质量系统。' and right['page_start'] == 73
                mark(r, '原页合句', None, 'PDF 第 73 页显示条内换行，后一句为引用', [right],
                     r['body_text'] + right['body_text'])
                r['joined'] = [right['unit_id']]
                r['issues'].discard('末尾待看')
                mark(right, '原页续句', r, '将续句挂回第21.307条，保留原文件中真正的第21.137条', [r])
            elif item == 'appendix':
                body, appendix = r['body_text'].split('\n附录', 1)
                assert norm(body) == '第三十一条本规定自发布之日起施行。'
                mark(r, '附录分离', None, '同来源网页与 PDF 第 5 页均在句号后转入附录', new_text=body)
                fixes[-1]['appendix_start'] = len(body) + 1
                r['issues'] -= {'超长', '跨五页及以上', '疑似混入附件', '末尾待看'}
            elif item == 'reference':
                assert r['page_start'] == 6 and r['compact'].startswith('第23条、CCAR-135')
                mark(r, '引文转节段待核', None, '标准第 5.5 节中引用其他文件，保留整段待按标准节段切分')
    # Only compare numbers after dealing with confirmed run-on references.
    for doc in by_doc.values():
        keep = [x for x in doc if not x['skip']]
        repeats = Counter(tag(r['label']) for r in keep)
        for r in keep:
            if repeats[tag(r['label'])] > 1:
                r['issues'].add('载体内重号')
        for a, b in zip(keep, keep[1:]):
            x, y = number(a['label']), number(b['label'])
            if x is None or y is None or y == x + 1:
                continue
            issue = '整条号跳跃' if y > x+1 else '整条号回退或重启'
            for r in (a,b):
                r['issues'].add(issue)
            gaps.append([a['source_id'], a['title'], a['catalog_status'], a['doc_version_id'],
                         issue, a['label'], b['label'], a['unit_id'], b['unit_id'], a['url']])

    # Do not pool different publications, even if the text or title is identical.
    by_label = defaultdict(list)
    for r in records:
        if not r['skip']:
            by_label[tag(r['label'])].append(r)
    for group in by_label.values():
        if len(group) == 1:
            continue
        if len(set(r['doc_version_id'] for r in group)) < len(group):
            for r in group:
                r['issues'].add('载体内重号')
            continue
        if len(set(norm(r['proposed']) for r in group)) > 1:
            for r in group:
                r['issues'].add('同来源同条号异文')
            stats['variant_groups'] += 1
            continue
        if not all(r['length'] for r in group):
            continue
        if len({r['proposed'] for r in group}) == 1:
            stats['exact_groups'] += 1
        else:
            stats['whitespace_groups'] += 1
        # Favour candidates with fewer warnings and a concrete PDF page.
        ordered = sorted(group,key=lambda r:(len(r['issues']),r['page_start'] is None,r['unit_id']))
        primary = ordered[0]
        for other in ordered[1:]:
            other.update(skip='同来源同文', replacement=primary['unit_id'])
        primary['alternates'] = [r['unit_id'] for r in ordered[1:]]
    return records


def make_trial(r, mapped):
    text = r['proposed']
    info = {k:r[k] for k in ('source_id','doc_version_id','unit_id','section','title','catalog_code',
             'label','catalog_status','publication_url','url','file_sha256','path','member',
             'page_start','page_end','review_status','flags')}
    if r['change'] == '附录分离':
        info['page_end'] = info['page_start']
    info.update(source_body_sha256=r['body_sha256'],body_sha256=digest(text), body_text=text,
        heading_path=json.loads(r['heading_path']), source_unit_ids=[r['unit_id'],*r['joined']],
        alternate_ids=r.get('alternates',[]),development_sample=mapped.get(r['unit_id']),
        edit=r['change'], chunks=list(chunks({'body_text':text})))
    return info


def run(base, out):
    if not __debug__:
        raise RuntimeError('Run checks without -O')
    out.mkdir(exist_ok=True, parents=True)
    dbfile = base/'corpus.sqlite3'
    mapped = {uid:key for key, uid in json.loads((base/'sample-check.json').read_bytes()).items()}
    stats, counts, risk, exact = Counter(), Counter(), Counter(), Counter()
    sections = defaultdict(Counter)
    statuses = defaultdict(Counter)
    versions, hashes = defaultdict(set), defaultdict(set)
    verified, fixes, gaps, first_pass, pairs = {}, [], [], [], []
    trial_keys, trial_sources, trial_texts = set(), set(), set()
    samples = {}
    with closing(sqlite3.connect(dbfile.resolve().as_uri()+'?mode=ro',uri=True)) as db, ExitStack() as stack:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        def output(name,header):
            fp = stack.enter_context((out/name).open('w', encoding='utf-8-sig',newline=''))
            w = csv.writer(fp)
            w.writerow(header.split('|'))
            return lambda row:w.writerow([safe_csv(v) for v in row])
        fields='栏目|目录状态|文件名|文号|条号|处理|复核信号|建议替代ID|单元ID|原件链接|PDF起页|PDF止页|来源ID|原文哈希|原文预览'
        detail = output('条款质量明细.csv',fields)
        todo = output('有效目录待复核.csv',fields)
        readable = output('试抽取.csv','栏目|目录状态|文件名|文号|条号|建议正文|原件链接|PDF起页|PDF止页|来源ID|单元ID|调整|同源其他载体|原文件提示|开发样例|审核状态')
        pilot = stack.enter_context((out/'试抽取.jsonl').open('w',encoding='utf8',newline='\n'))
        srcs = db.execute("SELECT DISTINCT source_id FROM units WHERE kind='article' ORDER BY source_id").fetchall()
        stats['sources']=len(srcs)
        for i,(source,) in enumerate(srcs,1):
            records = [dict(r) for r in db.execute("""SELECT * FROM evidence
                WHERE kind='article' AND source_id=? ORDER BY unit_id""",(source,))]
            audit_source(records,db,base,verified,stats,fixes,gaps,pairs)
            for r in records:
                uid, status, area = r['unit_id'], r['catalog_status'], r['section']
                stats['rows'] += 1
                stats['chunks'] += r['n_chunks']
                stats['blocks'] += r['block_count']
                exact[r['body_sha256']] += 1
                versions[r['body_sha256']].add(status)
                hashes[r['body_sha256']].add(source)
                if status!='有效':
                    decision='历史分存'
                elif r['skip']:
                    decision='同源合并' if r['skip']=='同来源同文' else '边界调整'
                elif r['issues']:
                    decision='待复核'
                else:
                    decision='可试抽'
                counts[decision]+=1
                sections[area][decision]+=1
                statuses[status][decision]+=1
                note = '、'.join(sorted(r['issues'] | ({r['skip']} if r['skip'] else set()) |
                                        ({r['change']} if r['change'] else set())))
                row=[area,status,r['title'],r['catalog_code'],r['label'],decision,note,r['replacement'],
                     uid,r['url'],r['page_start'],r['page_end'],source,r['body_sha256'],r['body_text'][:120]]
                detail(row)
                if decision=='待复核':
                    todo(row)
                    risk.update(r['issues'])
                if decision=='可试抽':
                    work = make_trial(r,mapped)
                    key = (source, tag(r['label']))
                    assert key not in trial_keys and work['review_status']=='pending'
                    trial_keys.add(key)
                    trial_sources.add(source)
                    trial_texts.add(work['body_sha256'])
                    readable([area,status,r['title'],r['catalog_code'],r['label'],work['body_text'],
                              r['url'],work['page_start'],work['page_end'],source,uid,r['change'],
                              '|'.join(work['alternate_ids']),r['flags'],mapped.get(uid,''),'待审'])
                    pilot.write(as_json(work)+'\n')
                    stats['trial_chunks'] += len(work['chunks'])
                    stats['trial_development'] += int(uid in mapped)
                if uid in mapped:
                    samples[mapped[uid]] = dict(unit_id=uid,decision=decision,note=note,replacement=r['replacement'])
                if decision in ('待复核','可试抽') and uid not in mapped:
                    first_pass.append((decision,area,source,uid,note,row))
            if i%150==0:print(i,'sources audited',flush=True)
        assert stats['rows']==db.execute("SELECT count(*) FROM units WHERE kind='article'").fetchone()[0]
        assert stats['chunks']==db.execute("SELECT count(*) FROM chunks c JOIN units u ON u.unit_id=c.parent_id WHERE u.kind='article'").fetchone()[0]
        assert len(samples)==len(mapped)
        stats['carriers']=len(verified)
        stats['trial_sources']=len(trial_sources)
        stats['trial_unique_texts']=len(trial_texts)
        assert stats['rows']==sum(counts.values()) and len(trial_keys)==counts['可试抽']
        assert stats['boundary_pairs']==len(pairs)
        write_pair=output('跨载体边界分歧.csv','建议|文件名|目录状态|前条号|后条号|前段末尾|后段开头|前单元ID|后单元ID|另一载体ID|前后段链接|另一载体链接')
        for pair in pairs:write_pair(pair)
        stats['unique_texts']=len(exact)
        stats['cross_source_texts']=sum(len(v)>1 for v in hashes.values())
        stats['mixed_status_texts']=sum('有效' in v and len(v)>1 for v in versions.values())
        stats['sequence_alerts']=len(gaps)
        write_gap=output('条号顺序复核.csv','来源ID|标题|目录状态|载体ID|信号|前条|后条|前单元ID|后单元ID|原件链接')
        for row in gaps:write_gap(row)
        # Stable review sample across columns and decisions. Prefer a different publication for each row.
        write_sample=output('首轮人工核对.csv',fields+'|边界是否正确|主体|动作|触发条件|例外|版本依据|复核结论')
        for lane in ('待复核','可试抽'):
            for column in ('FLFG','MHGZ','GFXWJ','BZGF'):
                seen=set()
                for dec,area,sid,uid,note,row in sorted(first_pass,key=lambda x:digest(x[3])):
                    if (dec,area)!=(lane,column) or sid in seen:continue
                    seen.add(sid)
                    write_sample(row+['']*7)
                    stats['audit_sample']+=1
                    if len(seen)>=5:break
    report=dict(snapshot=base.name,stats=stats,decisions=counts,by_column=sections,
                by_status=statuses,review_flags=risk,samples=samples)
    (out/'边界修复记录.jsonl').write_text(''.join(as_json(r)+'\n' for r in fixes),encoding='utf8',newline='\n')
    (out/'质量报告.json').write_text(json.dumps(report,indent=2,ensure_ascii=False,sort_keys=True)+'\n',encoding='utf8',newline='\n')
    print(as_json({'counts':counts,'checks':stats}))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,default=BASE)
    parser.add_argument('--out',type=Path,default=OUT)
    args=parser.parse_args()
    run(args.base,args.out)
