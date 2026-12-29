"""Audit known QA exposures, verify the references and lock the blind requests before inference."""
from collections import Counter, defaultdict
from contextlib import closing
import re

import caac_source_graph as sg
import caac_holdout as holdout
from caac_qa_reserve import near
from qa_dev.corpus import RESERVE
from qa_dev.cross_index import article, eligible

from .protocol import (ARCHIVE, CODE, COUNTS, CROSS, EXPECTED, REPEAT, ROOT, WORK, check,
                       fingerprint, load, norm, now, save_new, schedule, sha)


def previous_artifacts():
    folders = ('docs/思路总结/问答系统', 'scripts/qa_dev', 'data/caac/qa-pilot-v1',
               'data/caac/qa-development-v1/diagnostics')
    files = [p for folder in folders for p in (ROOT/folder).rglob('*')
             if p.suffix in ('.md', '.json', '.py', '.jsonl', '.html', '.js')
             and ARCHIVE not in p.parents and not p.name.startswith('10-')]
    files += [p for p in (ROOT/'scripts').glob('*.py') if re.match(
        r'(?:audit_qa|check_(?:agent|dialogue|development|cross|caac_ask|caac_qa)|caac_(?:ask|qa_)|build_qa)',
        p.name)]
    files += list((ROOT/'data/caac/graph-foundation-v1').glob('问答*.json'))
    return sorted(files)


def audit(cases, rows):
    prior = [p.read_text(encoding='utf-8-sig') for p in previous_artifacts()]
    old = '\n'.join(prior)
    ids = set(re.findall(r'caac-[a-z]+-[\d_]+', old))
    docs = {r['doc_version_id']: r for r in rows.values()}
    used = [r for r in docs.values() if r['title'] in old or r['source_id'] in ids]
    blocked = {r['doc_version_id'] for r in docs.values() if any(
        r['source_id'] == p['source_id'] or r['file_sha256'] == p['file_sha256']
        or near(holdout.family(r['title']), holdout.family(p['title'])) for p in used)}
    copies = {holdout.article(r['body_text']) for r in rows.values() if r['doc_version_id'] in blocked}
    references = [s for item in cases for s in item['sources'] + (
        [item['alternative']] if 'alternative' in item else [])]
    check(not blocked.intersection(r['doc_version_id'] for r in references), 'Previous QA source')
    check(not copies.intersection(holdout.article(rows[r['unit_id']]['body_text']) for r in references),
          'Copy of earlier QA source')
    cleaning = lambda s: re.sub(r'[\W_]', '', norm(s))
    prior_text = cleaning(old)
    prompts = [c['question'] for c in cases] + [c['standalone'] for c in cases if c.get('standalone')]
    check(len(set(map(cleaning, prompts))) == len(prompts), 'Duplicate initial prompts')
    check(not any(cleaning(q) in prior_text for q in prompts), 'Question reused verbatim')
    return dict(files=len(prior), prior_sha256=fingerprint(sorted(sha(v) for v in prior)),
                exposed_versions=len(used), excluded=sorted(blocked), remaining=len(docs)-len(blocked),
                reference_units=len({r['unit_id'] for r in references}),
                reference_sources=len({r['source_id'] for r in references}),
                reference_versions=len({r['doc_version_id'] for r in references}),
                reference_families=len({holdout.family(r['title']) for r in references}),
                sections=dict(Counter(c['sources'][0]['section'] for c in cases if c['sources'])),
                protected=fingerprint(load(RESERVE)), protected_families=120)


def validate(cases, rows):
    check([q['id'] for q in cases] == [f'{k}{i:02d}' for k, n in COUNTS.items()
                                     for i in range(1, n+1)], 'Unexpected composition')
    titles, corpus = defaultdict(list), defaultdict(list)
    for r in rows.values():
        titles[(norm(r['title']), article(r['label']))].append(r['unit_id'])
        corpus[r['doc_version_id']].append(r['body_text'])
    for c in cases:
        key = c['id']
        group = key[0]
        refs = c['sources']
        check(len(c['question']) <= 500 and c['reference'], key)
        check(bool(c.get('reply')) == (group in 'CD'), key)
        check(bool(c.get('gap')) == (group in 'UP'), key)
        check((not refs) == (c.get('gap') == '不存在条号'), key)
        if not refs:
            label, = re.findall(r'第[^条]{1,10}条', c['question'])
            check(norm(c['document']) in norm(c['question'])
                  and any(t == norm(c['document']) for t, _ in titles)
                  and not titles.get((norm(c['document']), article(label))), key)
        if group == 'C':
            check(c['distinction'] and c['standalone'] and c['alternative'], key)
        if group == 'D':
            check(sum(len(values) for (_, label), values in titles.items()
                      if label == article(refs[0]['label'])) > 1, key)
        if group == 'G':
            check(len(refs) == (2 if int(key[1:]) <= 4 else 3), key)
            for a, b in zip(refs, refs[1:]):
                check(a['doc_version_id'] == b['doc_version_id'] and
                      norm(b['label']) in norm(rows[a['unit_id']]['body_text']), key)
        for ref in refs + ([c['alternative']] if group == 'C' else []):
            src = rows[ref['unit_id']]
            check(all(src[k] == v for k, v in ref.items() if k != 'required'), key)
            check(sha(src['body_text']) == ref['body_sha256'], key)
            if group in 'ADGU':
                check(titles[(norm(src['title']), article(src['label']))] == [ref['unit_id']], key)
            if group in 'NPMC' and ref in refs:
                check(ref.get('required') and all(norm(s) in norm(src['body_text'])
                      for s in ref['required']), key)
            if group == 'U':
                check(c['gap'] not in src['body_text'], key)
            if group == 'P':
                check(c['gap'] in c['question'] and
                      not any(c['gap'] in t for t in corpus[src['doc_version_id']]), key)


def build():
    dataset = load(ARCHIVE/'cases.json')
    with closing(sg.readonly()) as db:
        rows, _ = eligible(db)
    check(len(rows) == EXPECTED['clauses'], 'Catalog changed')
    validate(dataset, rows)
    isolation = audit(dataset, rows)
    queue = schedule(dataset)
    base = ROOT/'scripts/qa_eval'
    files = {p.name: sha(p.read_text(encoding='utf8')) for p in
             (base/'run.py', base/'protocol.py', base/'freeze.py', ARCHIVE/'rubric.md')}
    index = ROOT/'data/caac/qa-development-v1'/EXPECTED['release_id']
    return dict(baseline=CODE, config=EXPECTED, cross=CROSS, receipt=load(next(index.glob('caac-*.json'))),
                article_release=sg.SNAPSHOT, counts=COUNTS, repeat=REPEAT, files=files, isolation=isolation,
                schedule_sha256=fingerprint(queue), cases_sha256=fingerprint(dataset)), queue


def main():
    lock, queue = build()
    target = ARCHIVE/'freeze.json'
    if not target.exists():
        save_new(target, dict(lock, frozen=now()))
    else:
        frozen = load(target)
        frozen.pop('frozen')
        check(lock == frozen, 'Freeze differs, preserving the first one')
    if (WORK/'schedule.json').exists():
        check(load(WORK/'schedule.json') == queue, 'Existing request file differs')
    else:
        save_new(WORK/'schedule.json', queue)
    print(lock['schedule_sha256'], len(queue), sum(len(r['messages']) for r in queue))
    print({k: v for k, v in lock['isolation'].items() if k != 'excluded'})


if __name__ == '__main__':
    main()
