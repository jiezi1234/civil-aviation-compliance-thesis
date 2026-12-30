"""Fixed questions and independent text targets for cross-article regression on the development service."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from qa_eval.protocol import (ARCHIVE, CROSS, EXPECTED, ROOT, check, fingerprint,
                              load, now, pack, schedule, verify_health)
from qa_eval.run import api, observe, record_turn
from qa_eval.scope_regression import source_hashes

WORK = ROOT / 'data/caac/qa-development-v1/links-04'
REPORT = ARCHIVE.parent / '13-跨条验证'
LOCK = 'f3c490f3ae7d398fa29ad4518cab461ef27e88e00c51a4e02fd21b68d73988a5'
RELEASE = '80975f8843ca0ac28ce22b643386384565fcb4a792dae34df6255d393b0224ae'
DIALOGUE = '4f4daf81e4bec6db9aaf1701890193aecc160853f5e89cb85cfa8e98d10b4281'

# Manually read from the articles, before running either projection. The public
# question is the only part of a task sent to the service. No runtime imports here.
CHAINS = [
    ('民用航空飞行标准委任代表和委任单位代表管理规定', '十五 十四 六'),
    ('民用航空通信导航监视设备飞行校验组织与实施工作细则', '八 七 六'),
    ('民用航空使用空域工作程序', '八十四 八十二 八十一'),
    ('民用航空人员体检合格证管理规则', '67.15 67.43 67.27'),
    ('民用航空器维修单位合格审定规则', '145.5 145.27 145.21'),
    ('民用机场专用设备管理规定', '九十 七十五 十二'),
    ('公共航空运输旅客服务管理规定', '五十九 三十二 三十一'),
    ('一般运行和飞行规则', '91.337 91.335 91.333 91.377'),
    ('小型商业运输和空中游览运营人运行合格审定规则', '135.31 135.121 135.123 135.27'),
    ('运输类旋翼航空器适航规定', '29.25 29.865 29.571 29.1529'),
    ('民用无人驾驶航空器运行安全管理规则', '92.61 92.93 92.55 92.75'),
    ('运输类飞机适航标准', '25.105 25.107 25.149 25.121'),
]
FILING = '《公共航空危险品运输地面服务代理人备案管理办法》第十四条'
DANGER = '《民用航空危险品运输管理规定》'
SMOKE = '《民用机场和民用航空器内禁止吸烟的规定》'
BOARD = '《民用航空人员体检合格证管理规则》'
TESTS = {
    'B01': (['从'+FILING+'到'+DANGER+'第四十七条，有哪条两跳引用链？'],
            [[FILING, DANGER+'第八十三条', DANGER+'第四十七条']]),
    'B02': ([SMOKE+'第十二条追溯一跳', '第二条路径', '继续追一跳', '再追一跳'],
            [[SMOKE+'第'+a+'条' for a in seq.split()] for seq in
             ('十二 八', '十二 九', '十二 九 五', '十二 九 五 三')]),
    'B03': (['从'+BOARD+'第67.43条（d）款追溯一跳到第67.27条'],
            [[BOARD+'第67.43条', BOARD+'第67.27条']]),
    'B04': (['从'+DANGER+'第八十三条第（三）项追溯一跳'],
            [[DANGER+'第八十三条', DANGER+'第四十七条']]),
    'B05': (['《民用航空通信导航监视设备飞行校验组织与实施工作细则》第八条直接引用了哪些条款？'],
            [['《民用航空通信导航监视设备飞行校验组织与实施工作细则》第'+a+'条' for a in ('八','六')]]),
    'X01': (['哪些条款引用了'+FILING+'？'], ['clarify']),
    'X02': (['从'+DANGER+'第四十七条到'+FILING+'能追溯两跳吗？'], ['insufficient_path']),
    'X03': (['从'+DANGER+'第八十三条第（三）项追溯一跳到第四十八条'], ['insufficient_path']),
    'X04': (['从'+BOARD+'第67.43条（b）款追溯一跳到第67.27条'], ['insufficient_path']),
    'X05': (['从《民用航空空中交通管制员执照管理办法》第八十一条追溯两跳到第七十九条'], ['clarify']),
    'X06': ([SMOKE+'第十二条之一引用了哪些规定？'], ['clarify']),
    'X07': (['从'+SMOKE+'第十二条到第三条追溯两跳'], ['insufficient_path']),
    'X08': (['从'+FILING+'追溯四跳'], ['clarify']),
    'X09': (['从'+FILING+'到'+DANGER+'第四十七条和第四十八条有几跳？'], ['clarify']),
    'X10': (['从'+SMOKE+'第九条到第五条第一项追溯一跳'], ['insufficient_path']),
}


def targets():
    goals = dict(TESTS)
    for i,(name, seq) in enumerate(CHAINS,1):
        numbers = seq.split()
        path = ['《'+name+'》第'+n+'条' for n in numbers]
        start,end = path[0], '第'+numbers[-1]+'条'
        hops = '两' if len(path)==3 else '三'
        question = [f'从{start}到{end}有哪些{hops}跳引用链？',
                    f'从{start}追溯{hops}跳到{end}，经过哪些条款？',
                    f'{start}到{end}的{hops}跳路径是怎样的？'][i%3]
        goals[f'L{i:02}'] = ([question],[path])
    return goals


def questions():
    cases = load(ARCHIVE/'cases.json')
    check(fingerprint(cases)==load(ARCHIVE/'freeze.json')['cases_sha256'], 'Frozen tasks changed')
    items = [t for t in schedule(cases) if t['key'][0] in 'GAMPU']
    extra = targets()
    items.extend(dict(key=key,messages=value[0]) for key,value in sorted(extra.items()))
    check(fingerprint([items,extra])==LOCK, 'Task or target drift')
    return items


def check_health(data,baseline):
    if baseline:
        verify_health(data)
        return
    check(all(data[k]==v for k,v in (EXPECTED | {'dialogue_release': DIALOGUE}).items()),
          'Different corpus, service or model')
    check(data['cross']['release_id']==RELEASE and data['cross']['published'] is False
          and RELEASE!=CROSS, 'Unexpected graph release')
    check(data['retrieval']['scope']=='development' and data['retrieval']['fusion']=='rrf'
          and set(data['retrieval']['methods'])=={'chroma','fts5'}
          and data['agent']['decision_policy']=='evidence-v1'
          and data['agent']['tool_diagnostics']=='v1', 'Different QA policy')


def conduct(client,index,path,tasks,baseline):
    health = api(client,'GET','/health')
    check_health(health,baseline)
    code = source_hashes()
    observed = {}
    with path.open('x',encoding='utf8',newline='\n') as stream, observe(index,observed):
        def append(data):
            stream.write(pack(data)+'\n')
            stream.flush()
            os.fsync(stream.fileno())
        append(dict(kind='start',baseline=baseline,health=health,code=code,locked=LOCK,started=now()))
        calls = 0
        for index_no,task in enumerate(tasks,1):
            token = api(client,'POST','/sessions')['token']
            turns = []
            try:
                for n,message in enumerate(task['messages'],1):
                    check(calls+9<=450, 'Request budget')
                    turn = record_turn(client,token,n,message,observed)
                    current = api(client,'GET','/sessions/current',token)
                    last = current['history'][-1]
                    turn.update({k:last[k] for k in ('search','link_release','coverage') if k in last})
                    stats = turn['runtime'].get('inference',{})
                    calls += (len(stats.get('chat_stages',[]))+stats.get('embeddings',0)
                              +stats.get('failed',0)+len(stats.get('rejected_stages',[])))
                    turns.append(turn)
            finally:
                api(client,'DELETE','/sessions/current',token)
            append(dict(key=task['key'],request_sha256=fingerprint(task),turns=turns,ended=now()))
            print(index_no,task['key'],[t['status'] for t in turns],flush=True)
        check(code==source_hashes() and health==api(client,'GET','/health'), 'Changed during run')
        append(dict(kind='end',sessions=len(tasks),finished=now(),calls=calls))


def capture(client,path,tasks):
    """Sanitized, replayable UI states from one isolated session. No authentication artifacts."""
    ids = {t['key']:t['messages'][0] for t in tasks}
    messages = [ids['G05'],ids['B05'],ids['G07'],
                '《民用航空导航设备开放与运行管理规定》第六十九条直接引用了哪些条款？',
                '下一组路径','上一组路径','第五条路径',*TESTS['B02'][0]]
    health = api(client,'GET','/health')
    check_health(health,False)
    token = api(client,'POST','/sessions')['token']
    try:
        with path.open('x',encoding='utf8',newline='\n') as stream:
            stream.write(pack(dict(health=health,code=source_hashes()))+'\n')
            for i,text in enumerate(messages):
                response = api(client,'POST','/sessions/turns',token,dict(message=text,revision=i))
                snapshot = response['session']
                entry = snapshot['history'][-1]
                entry['agent'].pop('request_id',None)
                check(entry['paths'] and entry['answer']==response['reply']['answer'],'Diagram missing path')
                sources = {c['ref']:api(client,'GET',f"/sessions/turns/{i+1}/sources/{c['ref']}",token)
                           for c in entry['citations']}
                item = dict(entry=entry,context=snapshot['context'],sources=sources)
                stream.write(pack(item)+'\n')
                print(i+1,entry['status'],len(entry['paths']),flush=True)
    finally:
        api(client,'DELETE','/sessions/current',token)


@contextmanager
def development_client():
    """The real API with a temporary index and private in-memory sessions."""
    WORK.mkdir(exist_ok=True,parents=True)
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
            yield client,index


# Supplemental diagnostics, kept separate from the original locked comparison.
MIXED = [
    '从《民用航空器驾驶员学校合格审定规则》第141.11条到第141.31条追溯两跳，并说明终点规定合格证内容变化时应当至少提前多少日向谁提出变更申请？',
    '从《民用航空导航设备开放与运行管理规定》第六十九条到第六十三条追溯两跳，并说明终点规定的每次检查差旅费上限是多少？',
    '从《民用航空器驾驶员学校合格审定规则》第141.11条到第141.31条追溯两跳，并说明终点规定当驾驶员学校训练规范的内容发生变化时，持有人应当至少提前多少日向谁提出变更申请？',
    '从《民用航空适航委任代表和委任单位代表管理规定》第183.43条追溯两跳到第183.61条，终点要求留下成员的哪些信息？',
    '从《民用航空导航设备开放与运行管理规定》第六十九条到第六十三条追溯两跳，沿途条款都规定了什么？',
]


def mixed(client,index,path):
    from qa_eval.run import session
    check_health(api(client,'GET','/health'),False)
    observed = {}
    with observe(index,observed), path.open('x',encoding='utf8',newline='\n') as out:
        out.write(pack(dict(code=fingerprint(source_hashes()),started=now(),messages=MIXED))+'\n')
        for n,q in enumerate(MIXED,1):
            t, = session(client,dict(messages=[q]),observed)
            out.write(pack(dict(key=f'Q{n:02}',turn=t))+'\n')
            print(n,t['status'],flush=True)
        out.write(pack(dict(finished=now()))+'\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--baseline',action='store_true',help='Run on the previous, v1 service code')
    parser.add_argument('--lock')
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument('--capture',action='store_true',help='Record public UI examples for browser tests')
    kind.add_argument('--mixed',action='store_true',help='Supplemental questions with a business subquestion')
    parser.add_argument('--output')
    args = parser.parse_args()
    tasks = questions()
    print(LOCK,len(tasks),sum(len(t['messages']) for t in tasks),flush=True)
    if not args.live:
        return
    check(args.lock==LOCK,'Confirm the question set before a metered run')
    name = args.output
    check(name and Path(name).name==name and name.endswith('.jsonl'), 'Expected unused filename')
    os.umask(0o077)
    WORK.mkdir(exist_ok=True,parents=True)
    path = WORK/name
    check(not path.exists(),'Existing result')
    with development_client() as (client,index):
        if args.capture:
            capture(client,path,tasks)
        elif args.mixed:
            mixed(client,index,path)
        else:
            conduct(client,index,path,tasks,args.baseline)


if __name__=='__main__':
    main()
