"""Recompute the independent assessment offline. No model calls or database writes."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json

from .judge import assess, base_key, inspect_turn, read_locked
from .metrics import aggregate
from .originals import check_originals, read_rows
from .protocol import ARCHIVE, WORK, check, fingerprint, load, save_new, schedule, sha
from .report import render

ROW_FIELDS = ('unit_id', 'title', 'label', 'doc_version_id', 'source_id', 'file_sha256',
              'body_sha256', 'page_start', 'page_end', 'body_text', 'url', 'section')
INPUT = ('cases.json', 'rubric.md', 'freeze.json', 'launch.json', 'start-only.jsonl',
         'run.jsonl', 'review.json', 'page-notes.json')
BASE = ('articles.json', 'originals.json', 'diagnostics.json')
OUTPUT = ('metrics.json', 'scores.json', '逐题核对.html')


def dump(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest():
    return {f: digest(ARCHIVE/f) for f in INPUT+BASE+OUTPUT}


def read_data():
    initial = ARCHIVE/'start-only.jsonl'
    check(digest(initial) == load(ARCHIVE/'launch.json')['start_only_sha256']
          and load(initial)['kind'] == 'start', 'The aborted preflight must contain only a header')
    cases, runs, first, last = read_locked(ARCHIVE/'run.jsonl')
    notes = load(ARCHIVE/'review.json')
    check(notes['run_sha256'] == digest(ARCHIVE/'run.jsonl')
          and set(notes['records']) == set(runs), 'Wrong review log or session IDs')
    refs = [s for c in cases.values() for s in
            c['sources'] + ([c['alternative']] if 'alternative' in c else [])]
    ids = {s['unit_id'] for s in refs}
    ids.update(c['unit_id'] for turns in runs.values() for t in turns for c in t['citations'])
    return cases, runs, first, last, notes['records'], refs, ids


def audited_rows(rows, refs, ids):
    check(set(rows) == ids, 'Unexpected article set')
    for u, r in rows.items():
        check(r['unit_id'] == u and sha(r['body_text']) == r['body_sha256'], 'Article hash mismatch')
    for ref in refs:
        r = rows[ref['unit_id']]
        check(all(r[k] == ref[k] for k in ROW_FIELDS if k in ref), 'Source changed')
    return rows


def score(cases, runs, rows, notes):
    judged = {}
    for k, replies in runs.items():
        case = cases[base_key(k)]
        judged[k] = [assess(inspect_turn(case, k, n, t, rows), t, review)
                     for n, (t, review) in enumerate(zip(replies, notes[k], strict=True), 1)]
    return judged, aggregate(judged, runs)


def audit_summary(native, rows):
    check(set(native) == set(rows), 'Incomplete source check')
    visual = load(ARCHIVE/'page-notes.json')['records']
    needed = {u for u, n in native.items() if n['body_match'] != 'normalized'}
    check(set(visual) == needed, 'Missing or obsolete page inspection')
    for uid, result in native.items():
        r = rows[uid]
        check(result['file_verified'] and result['file_sha256'] == r['file_sha256']
              and result['body_sha256'] == r['body_sha256'], 'Page audit mismatch')
        if uid in needed:
            check(visual[uid]['record_sha256'] == fingerprint(result) and visual[uid]['note'],
                  'Page review no longer matches the underlying file')
        for x in result['excerpts']:
            check(sha(r['body_text'][x['start']:x['end']]) == x['digest'], 'Excerpt mismatch')
    return dict(units=len(rows), files=len({r['file_sha256'] for r in rows.values()}),
                formats=dict(Counter(r['format'] for r in native.values())),
                body_matches=dict(Counter(r['body_match'] for r in native.values())),
                excerpts=dict(Counter(x['match'] for r in native.values() for x in r['excerpts'])),
                inspected=len(needed))

def replay(*, build=False, articles=False, pages=False, probe=False):
    if not build:
        check(manifest() == load(ARCHIVE/'sha256.json'), 'Archived files differ from their manifest')
    cases, runs, first, last, notes, refs, ids = read_data()
    files = {}
    if articles or pages or build:
        whole = read_rows(ids)
        rows = {u: {k: r[k] for k in ROW_FIELDS} for u, r in sorted(whole.items())}
        files['articles.json'] = dump(rows)
    else:
        rows = load(ARCHIVE/'articles.json')
    audited_rows(rows, refs, ids)
    if pages or build:
        native = check_originals(whole, runs)
        files['originals.json'] = dump(native)
    else:
        native = load(ARCHIVE/'originals.json')
    if probe or build:
        from .diagnose import probe as diagnose
        diagnostics = diagnose(cases, runs)
        files['diagnostics.json'] = dump(diagnostics)
    else:
        diagnostics = load(ARCHIVE/'diagnostics.json')
    judged, metrics = score(cases, runs, rows, notes)
    check(last['counts'] == metrics['all_runs']['calls'], 'Call count mismatch')
    check(metrics['main']['sessions']['total'] == 120 and metrics['main_turns']['turns'] == 142
          and metrics['all_runs']['turns'] == 176, 'Changed denominators')
    metrics['source_audit'] = audit_summary(native, rows)
    metrics['period'] = dict(started=first['started'], finished=last['finished'])
    files['metrics.json'] = dump(metrics)
    files['scores.json'] = dump(judged)
    files['逐题核对.html'] = render(cases, runs, rows, judged, notes, metrics, first['started'][:10], diagnostics)
    for name, text in files.items():
        target = ARCHIVE/name
        if build:
            target.write_text(text, encoding='utf8', newline='\n')
        else:
            check(target.read_text(encoding='utf8') == text, 'Could not reproduce '+name)
    if build:
        (ARCHIVE/'sha256.json').write_text(dump(manifest()), encoding='utf8', newline='\n')
    return metrics


def prepare():
    """Export only the locked questions to the private working directory. No online action."""
    tasks = schedule(load(ARCHIVE/'cases.json'))
    expected = load(ARCHIVE/'freeze.json')['schedule_sha256']
    check(fingerprint(tasks) == expected, 'Question export differs from the frozen schedule')
    target = WORK/'schedule.json'
    if target.exists():
        check(load(target) == tasks, 'Refusing to replace a different schedule')
    else:
        save_new(target, tasks)
    return expected


def audit_isolation():
    """Only possible with the original development DB, index receipt and prior QA records."""
    from .freeze import build
    baseline = load(ARCHIVE/'freeze.json')
    baseline.pop('frozen')
    change = load(ARCHIVE/'launch.json')
    check(baseline['files']['run.py'] == change['prior_run_sha256'], 'Wrong preflight baseline')
    baseline['files']['run.py'] = change['run_sha256']
    actual, tasks = build()
    check(actual == baseline and fingerprint(tasks) == baseline['schedule_sha256'],
          'Previous QA exposure records, index, schedule or source set changed')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument('--verify', action='store_true', help='Default. Compare archived results byte-for-byte')
    mode.add_argument('--prepare', action='store_true', help='Export the fixed request list only')
    mode.add_argument('--build', action='store_true', help='Rebuild derived files using local data and page reader')
    cli.add_argument('--articles', action='store_true', help='Check the full local article release')
    cli.add_argument('--pages', action='store_true', help='Also extract archived PDF and HTML text again')
    cli.add_argument('--probe', action='store_true', help='Also recheck local routing and graph catalog')
    cli.add_argument('--isolation', action='store_true', help='Recheck the original local development records')
    args = cli.parse_args()
    if args.prepare:
        print('schedule', prepare())
        return
    m = replay(build=args.build, articles=args.articles, pages=args.pages, probe=args.probe)
    if args.isolation:
        audit_isolation()
    print('Rebuilt' if args.build else 'Verified', m['main']['sessions'], m['all_runs']['turns'], 'turns')


if __name__ == '__main__':
    main()
