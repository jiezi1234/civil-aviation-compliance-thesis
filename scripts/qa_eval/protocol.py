"""Common invariants for the independent question study. No imports from Agent decision code."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import re
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / 'docs/思路总结/问答系统/附件/10-独立评估'
WORK = ROOT / 'data/caac/qa-development-v1/independent-01'
CODE = '29619164f4c6f9f2675fe6410467590f9557c85b'
EXPECTED = {
    'release_id': 'f13c8f4dbc0f2996d8fc9035fd9978b250a2a2219d96ccd6e579be943a1f7f06',
    'dialogue_release': '7060687cb9201664f1fb97892cec240a9bb3e3757d4339265e971203510b5fc6',
    'clauses': 13762, 'pieces': 21694, 'chat_model': 'deepseek-flash',
    'embedding_model': 'text-embedding-v3', 'live_models': True, 'published': False,
}
CROSS = '861c97d110e9bd631b1936e91a9f7cd14476e2e46578bc739abf2277adf1a0dc'
COUNTS = dict(N=50, M=10, A=8, G=8, P=8, U=14, D=8, C=14)
SEED = 'caac-qa-independent-01-20261229'
# Fixed before answers. Use a second call on a small, mixed subset for repeatability only.
REPEAT = 'N02 N08 N15 N25 N34 N43 N47 N49 M02 M08 P03 U05 C04 C07 C09 C12'.split()


def check(condition, message):
    if not condition:
        raise ValueError(message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def norm(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text))


def sha(text):
    return hashlib.sha256(text.encode('utf8')).hexdigest()


def pack(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=True, allow_nan=False)


def fingerprint(obj):
    return sha(pack(obj))


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save_new(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf8', newline='\n') as out:
        json.dump(obj, out, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False)
        out.write('\n')


def messages(case, control=False):
    if control:
        return [case['standalone']]
    return [case['question']] + ([case['reply']] if case.get('reply') else [])


def schedule(cases):
    """API payloads have no hints, grades, evidence IDs, expected results or model overrides."""
    known = {r['id']: r for r in cases}
    main = {k: messages(v) for k, v in known.items()}
    controls = {'S'+k[1:]: messages(v, True) for k, v in known.items() if k.startswith('C')}
    repeat = {'R'+k: main[k] for k in REPEAT}
    timed = []
    for group in (main, controls, repeat):
        for key in sorted(group, key=lambda k: sha(SEED+k)):
            timed.append({'key': key, 'messages': group[key]})
    return timed


def verify_health(health):
    check(all(health[k] == v for k, v in EXPECTED.items()), 'Different live model or release')
    check(health['cross']['release_id'] == CROSS and health['cross']['published'] is False,
          'Graph snapshot changed')
    check(health['retrieval']['scope'] == 'development' and health['retrieval']['fusion'] == 'rrf'
          and set(health['retrieval']['methods']) == {'chroma', 'fts5'}
          and health['agent']['decision_policy'] == 'evidence-v1'
          and health['agent']['tool_diagnostics'] == 'v1', 'Different service configuration')
