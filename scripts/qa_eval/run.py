"""Run one locked schedule on the server through an isolated instance of the same ASGI app.

No network listener, no changes to the serving process or persistent user sessions. Only
the existing configured model clients make external AI calls. No labels enter this file.
"""
import argparse
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time

from .protocol import (CODE, ROOT, WORK, check, fingerprint, load, now, pack, save_new,
                       sha, verify_health)


def code_check():
    # A later documentation or harness commit does not change the system under evaluation.
    exclude = [':(exclude)scripts/qa_eval/', ':(exclude)scripts/check_qa_independent.py']
    diff = subprocess.run(['git', 'diff', '--quiet', CODE, '--', 'scripts', 'pyproject.toml',
                           'uv.lock', *exclude], cwd=ROOT)
    check(diff.returncode == 0, 'Serving code differs from the frozen revision')


@contextmanager
def observe(index, observed):
    """Tap the actual returned IDs only. Never repeat a search or modify its values."""
    from qa_dev.agent_tools import Toolset
    from unittest.mock import patch

    def watch(fn, name):
        def record(*args, **kwargs):
            rows = fn(*args, **kwargs)
            observed[name] = [h['unit_id'] for h in rows]
            return rows
        return record

    invoke = Toolset.invoke

    def capture(tools, name, *args, **kwargs):
        result = invoke(tools, name, *args, **kwargs)
        if name == 'search_clauses' and 'hits' in result:
            observed['hits'] = [r['unit_id'] for r in result['hits']]
        if name == 'get_clauses':
            observed['read'] = list(tools.read)
        return result

    with ExitStack() as stack:
        for obj, label in ((index, 'vector'), (index.keywords, 'keyword')):
            stack.enter_context(patch.object(obj, 'search', watch(obj.search, label)))
        stack.enter_context(patch.object(Toolset, 'invoke', capture))
        yield


def api(client, method, path, token=None, payload=None):
    headers = {'Authorization': 'Bearer '+token} if token else {}
    reply = client.request(method, path, headers=headers, json=payload)
    expected = 201 if (method, path) == ('POST', '/sessions') else 204 if method == 'DELETE' else 200
    check(reply.status_code == expected, 'HTTP status '+str(reply.status_code))
    return reply.json() if reply.status_code != 204 else None


def verify_history(client, token, rev, citation):
    try:
        previous = api(client, 'GET', f"/sessions/turns/{rev}/sources/{citation['ref']}", token)
        return (all(previous[k] == citation[k] for k in ('start', 'end', 'focus'))
                and all(previous['source'][k] == citation[k] for k in
                        ('unit_id', 'doc_version_id', 'file_sha256', 'body_sha256'))
                and sha(previous['source']['span'][2]) == citation['body_sha256'])
    except (KeyError, ValueError, TypeError):
        return False


def record_turn(client, token, n, message, observed):
    observed.clear()
    start = time.monotonic()
    data = api(client, 'POST', '/sessions/turns', token, {'message': message, 'revision': n-1})
    elapsed = round((time.monotonic()-start)*1000, 2)
    entry = data['session']['history'][-1]
    reply = data['reply']
    agent = entry.get('agent', {})
    safe = {k: entry[k] for k in ('status', 'decision', 'answer', 'clarification', 'unanswered',
                                  'route', 'action', 'model_mode', 'missing', 'degraded') if k in entry}
    safe['runtime'] = {k: agent[k] for k in ('tools', 'fallback', 'inference', 'mode', 'as_of',
                                             'graph_hops', 'stop') if k in agent}
    safe['retrieval'] = observed.copy()
    safe['ms'] = elapsed
    safe['history_ok'] = (entry['message'] == message and entry['revision'] == n
                          and all(entry[k] == reply[k] for k in ('decision', 'answer', 'status'))
                          and len(entry['citations']) == len(reply['citations']))
    safe['citations'] = []
    for i, c in enumerate(entry['citations']):
        cite = {k: c[k] for k in ('ref', 'unit_id', 'title', 'label', 'start', 'end', 'focus',
                                  'doc_version_id', 'file_sha256', 'body_sha256', 'origin')}
        original = reply['citations'][i] if i < len(reply['citations']) else {}
        cite['history_ok'] = (all(original.get(k) == c[k] for k in
                                  ('ref', 'unit_id', 'title', 'label', 'start', 'end', 'focus'))
                              and sha(original.get('text', '')) == c['body_sha256']
                              and verify_history(client, token, n, c))
        safe['citations'].append(cite)
    safe['paths'] = [
        [{'src': s['source'], 'dst': s['target'], 'relation': s['relation'],
          'qualifier': s['qualifier'], 'spans': [
              [e['unit_id'], e['span'][0], e['span'][1], e['span'][2]] for e in s['evidence']]}
         for s in path['steps']] for path in reply.get('paths', []) if path['source'] == 'neo4j_cross']
    # The first five IDs should agree with the public log whenever that log was populated.
    for tool in agent.get('tools', []):
        if 'candidate_ids' in tool:
            check(tool['candidate_ids'] == observed.get('hits', [])[:5], 'Candidate trace mismatch')
    return safe


def session(client, task, observed):
    token = api(client, 'POST', '/sessions')['token']
    turns = []
    try:
        for n, text in enumerate(task['messages'], 1):
            turns.append(record_turn(client, token, n, text, observed))
    finally:
        api(client, 'DELETE', '/sessions/current', token)
    return turns


def execute(client, index, output, tasks, lock):
    health = api(client, 'GET', '/health')
    verify_health(health)
    header = dict(kind='start', locked=lock, code=CODE, health=health, started=now())
    observed = {}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf8', newline='\n') as out, observe(index, observed):
        def append(row):
            out.write(pack(row)+'\n')
            out.flush()
            os.fsync(out.fileno())

        append(header)
        counts = {'chat': 0, 'embedding': 0, 'failed': 0, 'rejected': 0}
        for j, task in enumerate(tasks, 1):
            check(sum(counts.values()) + 9*len(task['messages']) <= 850, 'Run budget exhausted')
            turns = session(client, task, observed)
            for turn in turns:
                stats = turn['runtime'].get('inference', {})
                counts['chat'] += len(stats.get('chat_stages', []))
                counts['embedding'] += stats.get('embeddings', 0)
                counts['failed'] += stats.get('failed', 0)
                counts['rejected'] += len(stats.get('rejected_stages', []))
            append(dict(key=task['key'], request_sha256=fingerprint(task), turns=turns, ended=now()))
            if j % 5 == 0 or j in (1, len(tasks)):
                print(f'{j}/{len(tasks)}', counts, flush=True)
        code_check()
        check(api(client, 'GET', '/health') == health, 'Configuration changed while running')
        append(dict(kind='end', sessions=len(tasks), counts=counts, finished=now()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Allow metered calls for the frozen schedule')
    parser.add_argument('--lock', required=True, help='SHA-256 of the pre-registered request schedule')
    parser.add_argument('--output', default='run.jsonl')
    args = parser.parse_args()
    if not args.live:
        parser.error('No live calls without --live')
    check(Path(args.output).name == args.output and args.output.endswith('.jsonl'), 'Use a new local filename')
    os.umask(0o077)
    code_check()
    tasks = load(WORK/'schedule.json')
    check(fingerprint(tasks) == args.lock and len(tasks) == 150
          and sum(len(t['messages']) for t in tasks) == 176, 'Unexpected schedule')
    output = WORK/args.output
    check(not output.exists(), 'Refusing to overwrite prior measurements')
    from dotenv import dotenv_values
    from fastapi.testclient import TestClient
    from qa_dev.api import make_app
    from qa_dev.development import DevelopmentCorpus, RETRIEVAL_ROOT
    from qa_dev.development_index import DevelopmentIndex
    from qa_dev.provider import deepseek_key
    cfg = dotenv_values(ROOT/'.env')
    cfg['DEEPSEEK_API_KEY'] = deepseek_key(cfg)
    corpus = DevelopmentCorpus()
    # The production server has one active-turn slot. Work with a checksummed copy, including
    # native vector index files, so that the evaluation never occupies that slot or writes its DB.
    with TemporaryDirectory(dir=WORK) as tmp:
        shutil.copytree(RETRIEVAL_ROOT/corpus.release, Path(tmp)/corpus.release)
        index = DevelopmentIndex(corpus, root=Path(tmp))
        index.open()
        app = make_app(corpus, index, cfg, live=True, provider='deepseek', session_path=':memory:')
        with TestClient(app) as client:
            execute(client, index, output, tasks, args.lock)


if __name__ == '__main__':
    main()
