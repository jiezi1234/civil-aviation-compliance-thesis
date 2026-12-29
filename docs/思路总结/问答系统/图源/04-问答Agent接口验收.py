"""Replay public examples through the loopback API and export only tool statistics and labels."""
from argparse import ArgumentParser
from http.client import HTTPConnection
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SAMPLES = ROOT/"docs/开题报告/02-问答样例与需求/民航合规问答样例.md"
ADDRESS = "《公共航空危险品运输地面服务代理人备案管理办法》第十四条"
SEARCH,LOOKUP,FIND,GET = "search_clauses","lookup_entities","find_clause_paths","get_clauses"


def check(port):
    client = HTTPConnection("127.0.0.1",port,timeout=20)

    def fetch(path,form=None,token=None,method=None):
        headers = {"Content-Type":"application/json"}
        if token:
            headers["Authorization"] = "Bearer "+token
        client.request(method or ("GET" if form is None else "POST"),path,
                       None if form is None else json.dumps(form),headers)
        response = client.getresponse()
        body = response.read()
        assert response.status in (200,201,204),(path,response.status)
        return json.loads(body) if body else None

    health = fetch("/health")
    assert not health["live_models"] and not health["published"]
    assert health["agent"]["read_only"] and set(health["agent"]["tools"])=={SEARCH,LOOKUP,FIND,GET}
    examples = fetch("/examples")
    cases = []
    requests = set()

    def capture(label,r,status,hops):
        a = r["agent"]
        assert a["request_id"] not in requests
        requests.add(a["request_id"])
        assert a["release_id"]==health["dialogue_release"]
        assert not r["published"] and a["stop"]==r["status"]==status and a["graph_hops"]==hops
        assert len(a["tools"])<=8
        for c in r["citations"]:
            row = r["sources"][c["ref"]]
            assert row["span"][2][c["start"]:c["end"]]==c["focus"]
        steps = [s for p in r["paths"] if p["source"]=="neo4j_cross" for s in p["steps"]]
        for step in steps:
            assert step["evidence_ids"]==[e["evidence_id"] for e in step["evidence"]]
            for e in step["evidence"]:
                row = r["sources"][e["ref"]]
                lo,hi,text = e["span"]
                assert row["span"][2][lo:hi]==text and row["doc_version_id"]==e["version"]
                assert all(row[k]==e[k] for k in ("file_sha256","body_sha256"))
        calls = [{k:e[k] for k in ("tool","by","backend","status","count","hops","queries","proofs","guard")
                  if k in e} for e in a["tools"]]
        cases.append(dict(case=label,status=status,mode=a["mode"],hops=hops,tools=calls,
                          clauses=[c["label"] for c in r["citations"]],missing=r.get("missing",[])))
        return [e["tool"] for e in a["tools"]]

    demo = fetch("/examples/agent")
    names = capture("公开示例",demo,"source_only",2)
    assert demo["agent"]["mode"]=="replay" and FIND in names
    assert demo["agent"]["tools"][-1]["proofs"]==8 and len(demo["citations"])==5
    assert "《" not in examples["agent"]["question"] and "跳" not in examples["agent"]["question"]
    vector,hybrid = [fetch("/ask",examples["actor"]|{"mode":m}) for m in ("vector","hybrid")]
    assert vector["hits"]==hybrid["hits"] and not vector["paths"] and hybrid["paths"]
    assert capture("同题纯向量",vector,"source_only",0)==[SEARCH,GET]
    capture("同题图谱增强",hybrid,"source_only",0)
    named = fetch("/ask",{"question":ADDRESS+"原文"})
    assert capture("按文件与条号查关联库原文",named,"source_only",0)==[SEARCH,LOOKUP,GET]
    assert named["citations"][0]["label"]=="第十四条"
    stop = fetch("/ask",{"question":ADDRESS+"至第十六条"})
    capture("未支持的范围不可折算为首条",stop,"unsupported_scope",0)
    explicit = fetch("/ask",{"question":ADDRESS+"追溯两跳，关注备案材料"})
    capture("明确指定起点和两跳",explicit,"source_only",2)
    qs = [s.split("**问题**")[-1].strip() for s in SAMPLES.read_text(encoding="utf-8").splitlines()
          if s.startswith("**问题**")]
    assert len(qs)==5
    key = fetch("/sessions",{})["token"]
    try:
        def say(n,text):
            return fetch("/sessions/turns",dict(message=text,revision=n),key)["reply"]
        first = say(0,qs[3])
        capture("Q04 未排除空管特殊情形",first,"clarify",1)
        assert first["missing"]==["is_atc"] and "由机场管理机构上传" in first["answer"]
        assert "12小时" not in str(first)
        second = say(1,"否")
        capture("Q04 补充空管条件",second,"source_only",2)
        assert "12小时" in second["answer"]
        assert capture("回查 E3",say(2,"E3 原文"),"source_only",0)==[GET]
        last = fetch("/sessions/turns",dict(message=qs[4],revision=3,action="new"),key)["reply"]
        assert FIND not in capture("Q05 疑似损伤",last,"clarify",0)
        assert "12小时" not in str(last) and not last["paths"]
        assert last["missing"]==["confirmed","reportable","emergency"]
    finally:
        fetch("/sessions/current",token=key,method="DELETE")
        client.close()
    return dict(published=False,live_models=False,release_id=health["dialogue_release"],
                graph_release=health["cross"]["release_id"],shared_clauses=health["clauses"],
                shared_chunks=health["pieces"],linked_clauses=health["cross"]["linked_and_support"],
                example=examples["agent"]["question"],cases=cases)


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--preview",action="store_true")
    parser.add_argument("--save",action="store_true")
    args = parser.parse_args()
    result = check(18783 if args.preview else 18781)
    if args.save:
        target = Path(__file__).resolve().parents[1]/"附件"/"04-问答Agent接口验收.json"
        target.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    for case in result["cases"]:
        print(case["case"],case["status"],case["hops"],[e["tool"] for e in case["tools"]])
