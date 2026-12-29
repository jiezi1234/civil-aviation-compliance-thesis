"""Run the development QA pipeline. No external model requests without --live."""
from argparse import ArgumentParser
import os
import json

from dotenv import dotenv_values
import caac_source_graph as sg
from qa_dev.corpus import Corpus,WORK
from qa_dev.development import DevelopmentCorpus
from qa_dev.development_index import DevelopmentIndex
from qa_dev.provider import CHAT_MODELS, Models, ProviderError, deepseek_key
from qa_dev.retrieval import Index
from qa_dev.flow import Question,pipeline,ask
from qa_dev.demo import QUESTIONS


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=["build","demo","agent-demo","ask","serve"])
    parser.add_argument("question",nargs="?")
    parser.add_argument("--live",action="store_true",help="Allow online chat and embedding requests")
    parser.add_argument("--provider",choices=CHAT_MODELS,default="dashscope",
                        help="Chat and tool model provider. The embedding model stays fixed.")
    parser.add_argument("--mode",choices=["vector","hybrid"],default="hybrid")
    parser.add_argument("--scope", choices=["pilot","development"],
                        help="Retrieval scope for ask/serve. Defaults to the configured service scope.")
    parser.add_argument("--port", type=int, default=18781, help="Loopback HTTP port for serve")
    parser.add_argument("--hops",type=int,choices=[1,2,3])
    parser.add_argument("--facts",type=json.loads,default={})
    parser.add_argument("--json",action="store_true")
    args=parser.parse_args()
    if args.scope and args.command not in {"ask","serve"}:
        parser.error("Use build_qa_development.py to build the development index. Demos use the pilot.")
    if not 1024 <= args.port <= 65535:
        parser.error("Invalid loopback port")
    if args.command=="ask" and not args.question:
        parser.error("A question is required")
    if args.command=="agent-demo" and (args.question or args.facts or args.hops or args.mode!="hybrid"):
        parser.error("agent-demo runs the fixed public example only")
    if os.name!="nt":
        os.umask(0o077)
    config=dotenv_values(sg.ROOT/".env")
    if args.live and args.provider=="deepseek" and args.command!="build":
        try:
            config["DEEPSEEK_API_KEY"] = deepseek_key(config)
        except ProviderError:
            parser.error("DeepSeek credential unavailable")
    scope_file = sg.ROOT/".dev"/"dialogue-scope"
    scope = args.scope or (scope_file.read_text(encoding="utf8").strip()
                           if args.command in {"ask","serve"} and scope_file.exists() else "pilot")
    if scope not in {"development","pilot"}:
        parser.error("Invalid retrieval scope")
    corpus = DevelopmentCorpus() if scope=="development" else Corpus()
    models=Models(config,live=args.live,provider=args.provider,cache=args.command!="ask" or not args.live,
                  limit=7 if args.command=="agent-demo" else 9 if args.command=="ask" else 30)
    try:
        idx = DevelopmentIndex(corpus) if scope=="development" else Index(corpus)
        if args.command=="build":
            print(sg.pack(idx.build(models)))
            return
        idx.open()
        if args.command=="serve":
            import uvicorn
            from qa_dev.api import make_app
            # Preview instances must not read, purge or advance active browser sessions.
            sessions = WORK/"dialogue.sqlite3" if args.port == 18781 else ":memory:"
            uvicorn.run(make_app(corpus,idx,config,live=args.live,provider=args.provider,
                                 session_path=sessions),host="127.0.0.1",port=args.port,
                        access_log=False)
            return
        workflow=pipeline(corpus,idx,config,models)
        if args.command=="agent-demo":
            out=ask(workflow,corpus,Question(**QUESTIONS["agent"]))
            if args.json:
                print(sg.pack(out))
            else:
                print(out["status"],out["answer"])
                for step in out["agent"]["tools"]:
                    print(step["order"],step["by"],step["tool"],step["backend"],step["status"],
                          step.get("hops",""),step.get("count",""))
                print("planner",out["agent"]["mode"],out["agent"]["planner_errors"])
            if out["status"]!="source_only" or out["agent"]["graph_hops"]!=2:
                raise SystemExit("Incomplete agent demo")
            return
        if args.command=="ask":
            request=Question(question=args.question,mode=args.mode,facts=args.facts,
                             **({"hops":args.hops} if args.hops else {}))
            out=ask(workflow,corpus,request)
            if args.json:
                print(sg.pack(out))
            else:
                print(out["answer"])
                for c in out.get("citations",[]):
                    print(c["ref"],c["url"])
                for p in out.get("paths",[]):
                    label=("Neo4j 候选上下文" if p["source"]=="neo4j" else "Neo4j 跨条追溯")
                    print(label,corpus.samples.get(p["unit_id"],p["unit_id"]),
                          " ".join(f'—{e["relation"]}→ {e["target"]}' for e in p["steps"]))
                if out.get("degraded"):
                    print("降级",out["degraded"])
                if out["status"]=="unavailable":
                    print("服务不可用或没有匹配的历史回复。使用 --live 允许模型调用。")
            return
        report={}
        for key,params in QUESTIONS.items():
            if key=="agent":
                # This example has its own tool-choice test, outside the paired experiment.
                continue
            for mode in ("vector","hybrid"):
                req=Question(**params,mode=mode)
                result=ask(workflow,corpus,req)
                report[key+"_"+mode]=dict(request=req.model_dump(),result=result)
                print(key,mode,result["status"],[x["label"] for x in result.get("citations",[])],
                      "paths",len(result.get("paths",[])),flush=True)
        for name,params in [("missing",{"facts":{}}),("depth1",{"hops":1})]:
            req=Question(**(QUESTIONS["path"]|params))
            result=ask(workflow,corpus,req)
            report[name]=dict(request=req.model_dump(),result=result)
            print(name,result["status"],flush=True)
        target=WORK/("flow-live.json" if args.live else "flow-replay.json")
        target.write_text(sg.pack(dict(runs=report,usage=models.calls)),encoding="utf8")
        if any(p["result"]["status"] in {"invalid_evidence","unavailable"} for p in report.values()):
            raise SystemExit("Check failed stages in "+target.name)
    finally:
        if args.command!="ask" and not (args.command=="agent-demo" and args.json):
            charged=[e for e in models.calls if not e["cached"]]
            print("model requests",len(charged),"tokens",
                  sum((e["usage"] or {}).get("total_tokens",0) for e in charged),flush=True)
        models.close()


if __name__=="__main__":
    main()
