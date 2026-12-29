"""Run only the frozen clarification, single-question control, or transfer cases.

Use an isolated development index and in-memory HTTP sessions. Neither labels nor
previous answers go to the Agent. No model requests unless --live and --lock agree.
"""
import argparse
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from qa_eval.protocol import (ARCHIVE, ROOT, check, fingerprint, load, now, pack,
                              schedule, sha, verify_health)
from qa_eval.run import observe, api, record_turn

WORK = ROOT/'data/caac/qa-development-v1/context-02'
RESULTS = ARCHIVE.parent/'11-上下文承接'
ARMS = {'dialogue': (22,44), 'control': (14,14)}


def transfer_cases():
    spec = RESULTS/'transfer.json'
    # The isolated server test directory can carry the frozen file before deployment.
    return load(spec if spec.is_file() else Path(__file__).with_name('transfer.json'))


def questions(arm):
    cases = load(ARCHIVE/'cases.json')
    check(fingerprint(cases) == load(ARCHIVE/'freeze.json')['cases_sha256'], 'Changed original questions')
    if arm == 'transfer':
        tasks = [dict(key=r['key'],messages=r['messages']) for r in transfer_cases()]
        check(1 <= len(tasks) <= 30 and sum(len(r['messages']) for r in tasks)<=70, 'Transfer budget')
        check(len(set(t['key'] for t in tasks))==len(tasks) and all(t['messages'] for t in tasks),'Invalid cases')
        return tasks
    prefix = 'CD' if arm=='dialogue' else 'S'
    tasks = [t for t in schedule(cases) if t['key'][0] in prefix]
    check((len(tasks),sum(len(r['messages']) for r in tasks))==ARMS[arm], 'Wrong regression set')
    return tasks


def source_hashes():
    import qa_dev
    folder = Path(qa_dev.__file__).parent
    return {p.name:sha(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*.py'))}


def conduct(client,index,path,arm,tasks):
    health = api(client,'GET','/health')
    verify_health(health)
    observed = {}
    header = dict(kind='start', arm=arm, started=now(), health=health, code=source_hashes(),
                  locked=fingerprint(tasks))
    if arm=='transfer':
        header['reference_lock'] = fingerprint(transfer_cases())
    with path.open('x',encoding='utf8',newline='\n') as stream, observe(index,observed):
        def append(data):
            stream.write(pack(data)+'\n')
            stream.flush()
            os.fsync(stream.fileno())
        append(header)
        calls = 0
        for i,task in enumerate(tasks,1):
            token = api(client,'POST','/sessions')['token']
            turns = []
            try:
                for n,message in enumerate(task['messages'],1):
                    check(calls+9<=440, 'Metered request budget')
                    turn = record_turn(client,token,n,message,observed)
                    item = api(client,'GET','/sessions/current',token)['context']
                    turn['root'] = item.get('root','')
                    turn['refinements'] = item.get('refinements',[])
                    turn['facts'] = item.get('facts',{})
                    stats = turn['runtime'].get('inference',{})
                    calls += (len(stats.get('chat_stages',[]))+stats.get('embeddings',0)
                              +stats.get('failed',0)+len(stats.get('rejected_stages',[])))
                    turns.append(turn)
            finally:
                api(client,'DELETE','/sessions/current',token)
            append(dict(key=task['key'], request_sha256=fingerprint(task), turns=turns, ended=now()))
            print(i,task['key'],[t['action']+'/'+t['decision']['reason'] for t in turns],flush=True)
        check(header['code']==source_hashes() and health==api(client,'GET','/health'), 'Changed during run')
        append(dict(kind='end', sessions=len(tasks), finished=now(), calls=calls))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('arm',choices=[*ARMS,'transfer'])
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--lock')
    parser.add_argument('--output')
    args = parser.parse_args()
    tasks = questions(args.arm)
    print(args.arm,fingerprint(tasks),len(tasks),sum(len(t['messages']) for t in tasks),flush=True)
    if not args.live:
        return
    check(args.lock==fingerprint(tasks), 'Wrong question lock')
    name = args.output or args.arm+'.jsonl'
    check(Path(name).name==name and name.endswith('.jsonl'),'Use a new filename')
    path = WORK/name
    os.umask(0o077)
    WORK.mkdir(exist_ok=True,parents=True)
    check(not path.exists(), 'Existing output')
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
            conduct(client,index,path,args.arm,tasks)


if __name__=='__main__':
    main()
