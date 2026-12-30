"""Re-run a fixed set of public development questions with the existing isolated HTTP harness."""
import argparse
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from qa_eval.protocol import ARCHIVE, ROOT, check, fingerprint, load, now, pack, schedule, verify_health
from qa_eval.scope_regression import conduct, source_hashes

# All sessions with a technical error, transport failure or rejected response in
# the first evaluation, then four controls. Keep original order and repeats.
KEYS = "N49 U05 N45 C12 N10 P07 C07 C14 U03 U02 D06 C08 C09 C11 S13 S01 RP03 RC09 RC07 RC12 G04 A01 N01 U14".split()
LOCK = 'bbabb90bda825378d94a3ca6141f205894f8c695e16e95a69166750e34deb905'
WORK = ROOT/'data/caac/qa-development-v1/resilience-03'


def questions():
    cases = load(ARCHIVE/'cases.json')
    check(fingerprint(cases) == load(ARCHIVE/'freeze.json')['cases_sha256'], 'Original cases changed')
    tasks = [t for t in schedule(cases) if t['key'] in KEYS]
    check(fingerprint(tasks) == LOCK, 'Regression questions changed')
    return tasks


def drill(client,index,path,tasks):
    """Fault a single stage, inspect its committed history, and submit one explicit retry.

    No production instance or shared session is modified. The injected attempt is
    recorded in the trace, but only actual invocations of the SDK count as calls.
    """
    from collections import Counter
    from unittest.mock import patch
    from qa_dev.cross_store import GraphReader, Offline
    from qa_dev.provider import Models
    from qa_eval.run import api, observe, record_turn

    health = api(client,'GET','/health')
    verify_health(health)
    scenarios = {'N49':'select','C09':'select','G04':'graph'}
    observed, calls = {}, Counter()
    original = Models._complete
    target = None

    def inject(model,client,stage,*args):
        if stage==target:
            raise TimeoutError
        calls[stage] += 1
        check(sum(calls.values())<=70,'Drill call budget')
        return original(model,client,stage,*args)

    with path.open('x',encoding='utf8',newline='\n') as out, observe(index,observed), \
            patch.object(Models,'_complete',inject):
        def save(row):
            out.write(pack(row)+'\n')
            out.flush()
            os.fsync(out.fileno())

        save(dict(kind='start',locked=LOCK,health=health,code=source_hashes(),started=now()))
        for key,problem in scenarios.items():
            messages = next(t['messages'] for t in tasks if t['key']==key)
            token = api(client,'POST','/sessions')['token']
            trace,states = [],[]

            def record(message):
                trace.append(record_turn(client,token,len(trace)+1,message,observed))
                session = api(client,'GET','/sessions/current',token)
                session.pop('expires_at',None)
                for item in session['history']:
                    item.get('agent',{}).pop('request_id',None)
                check(token not in pack(session),'Unexpected session credential')
                states.append(session)

            try:
                for message in messages[:-1]:
                    record(message)
                target = problem
                if problem=='graph':
                    with patch.object(GraphReader,'open',side_effect=Offline):
                        record(messages[-1])
                else:
                    record(messages[-1])
                target = None
                record('重试本题')
                save(dict(key=key,problem=problem,states=states,turns=trace))
                print(key,[t['decision']['reason'] for t in trace],flush=True)
            finally:
                api(client,'DELETE','/sessions/current',token)
        save(dict(kind='end',calls=dict(calls),finished=now(),runtime=api(client,'GET','/health/runtime')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--drill',action='store_true',help='Exercise three failures and manual recovery')
    parser.add_argument('--lock')
    parser.add_argument('--output')
    args = parser.parse_args()
    tasks = questions()
    print(LOCK, len(tasks), sum(len(t['messages']) for t in tasks),flush=True)
    if not args.live:
        return
    check(args.lock==LOCK, 'Explicit confirmation of question lock required')
    name = args.output
    check(name and Path(name).name==name and name.endswith('.jsonl'), 'Use a new filename')
    os.umask(0o077)
    WORK.mkdir(exist_ok=True,parents=True)
    path = WORK/name
    check(not path.exists(),'Existing output')
    from fastapi.testclient import TestClient
    from dotenv import dotenv_values
    from qa_dev.api import make_app
    from qa_dev.development import DevelopmentCorpus, RETRIEVAL_ROOT
    from qa_dev.development_index import DevelopmentIndex
    from qa_dev.provider import deepseek_key
    settings = dotenv_values(ROOT/'.env')
    settings['DEEPSEEK_API_KEY'] = deepseek_key(settings)
    corpus = DevelopmentCorpus()
    with TemporaryDirectory(dir=WORK) as tmp:
        shutil.copytree(RETRIEVAL_ROOT/corpus.release,Path(tmp)/corpus.release)
        index = DevelopmentIndex(corpus,root=Path(tmp))
        index.open()
        app = make_app(corpus,index,settings,live=True,provider='deepseek',session_path=':memory:')
        with TestClient(app) as client:
            if args.drill:
                drill(client,index,path,tasks)
            else:
                conduct(client,index,path,'resilience',tasks)


if __name__=='__main__':
    main()
