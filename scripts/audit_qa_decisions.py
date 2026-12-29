"""Reproducible development probes. Only the listed public examples can be submitted."""
import argparse
from datetime import datetime
import json
from urllib.request import Request, urlopen

import caac_source_graph as sg
from qa_dev.development import RETRIEVAL_ROOT
from qa_dev.sessions import CHINA

ENGINE = "飞机在飞行中发生发动机异常怎么办"
DRILL = "残损航空器搬移综合性演练由谁组织"
ACTOR = "第二十四条"
# Question, expected reason, expected label if checking a positive result.
CASES = {
    "追问并回查": [(ENGINE,"ambiguous_goal",None),("机组处置","missing_event",None),
                 ("发动机失效","verified_source","第121.561条"),("{ref} 原文","verified_source","第121.561条")],
    "未知条件": [(ENGINE,"ambiguous_goal",None),("我不清楚","unresolved_scope",None)],
    "序号选择": [("航班延误怎么办","ambiguous_goal",None),("第二个","verified_source","第二十九条")],
    "同号条文": [("第二十九条的原文是什么？","ambiguous_document",None),("航班正常管理规定","verified_source","第二十九条")],
    "明确问题": [(DRILL+"，至少多久组织一次？","verified_source",ACTOR)],
    "部分查证": [(DRILL+"？每位参演人员的法定餐费补贴是多少元？","partial_evidence",ACTOR)],
    "无直接依据": [("《航班正常管理规定》第二十九条有没有规定航班延误时必须给旅客发蓝色抱枕？","no_direct_evidence",None)],
    "缺少文件": [("《不存在的民航飞行模拟规则》第九百九十九条原文","document_not_found",None)],
    "报告条件": [("境内机场已确认外来物损伤航空器事件，符合报告标准，谁上传签字确认表，报告表何时填报？",
                  "missing_fact","第二十八条"),("属于紧急事件，空管单位不是事发相关单位。","verified_source","第十四条")],
    "切换话题": [(ENGINE,"ambiguous_goal",None),("换个话题，航班延误怎么办","ambiguous_goal",None)],
}


VERSION = ("民用航空法第一条原文","ambiguous_version",None)
ARTICLE = ("第一条原文","ambiguous_document",None)
ADDRESS_CASES = {
    "省略书名号": [("航班正常管理规定第二十九条原文","verified_source","第二十九条")],
    "分隔条号": [("请查 航班正常管理规定 第 29 条 全文","verified_source","第二十九条")],
    "口语补充": [("第二十九条原文","ambiguous_document",None),
                 ("我想查的是航班正常管理规定","verified_source","第二十九条")],
    "指定年份": [("2021年版民用航空法第一条原文","verified_source","第一条")],
    "补充年份": [VERSION,("2026年版","verified_source","第一条")],
    "依次补充文件和版本": [ARTICLE,("民用航空法","ambiguous_version",None),("第一个","verified_source","第一条")],
    "未收录年份": [VERSION,("2020","version_not_found",None)],
    "版本效力": [VERSION,("现行的","unverified_version",None)],
    "仅一版有候选": [("民用航空法第二百一十六条原文","ambiguous_version",None),
                     ("2021","document_not_found",None)],
}
LAW = "中华人民共和国民用航空法"
EXPECTED_TITLES = {
    "省略书名号":"航班正常管理规定","分隔条号":"航班正常管理规定","口语补充":"航班正常管理规定",
    "指定年份":LAW+"（2021年版）","补充年份":LAW+"（2026年7月1日起施行）",
    "依次补充文件和版本":LAW+"（2021年版）",
}


def run(port, *, addresses=False):
    def api(path, verb="GET", data=None, token=None):
        headers = {"Content-Type":"application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        body = sg.pack(data).encode() if data is not None else None
        url = f"http://127.0.0.1:{port}"+path
        with urlopen(Request(url,data=body,headers=headers,method=verb),timeout=120) as response:
            return json.load(response) if response.status!=204 else None

    health = api("/health")
    sg.ensure(health["retrieval"]["scope"]=="development" and health["live_models"]
              and health["chat_model"]=="deepseek-flash"
              and health["agent"]["decision_policy"]=="evidence-v1","Expected live development service")
    report = dict(checked_on=datetime.now(CHINA).isoformat(timespec="seconds"),model=health["chat_model"],
                  release=health["release_id"],policy=health["agent"]["decision_policy"],results=[])
    cases = ADDRESS_CASES if addresses else CASES
    for case, turns in cases.items():
        token = api("/sessions","POST")["token"]
        first = None
        try:
            for n,(question,expected,label) in enumerate(turns):
                if "{ref}" in question and not first:
                    report["results"].append(dict(case=case,turn=n+1,expected=expected,passed=False,
                                                  skipped="no_previous_source"))
                    continue
                text = question.format(ref=first["ref"] if first else "")
                data = api("/sessions/turns","POST",dict(message=text,revision=n),token)
                entry = data["session"]["history"][-1]
                reply, choice = data["reply"],entry["decision"]
                checked = (entry["revision"]==n+1 and choice==reply["decision"] and
                           entry["answer"]==reply["answer"] and choice["reason"]==expected)
                citations = reply["citations"]
                for c in citations:
                    sg.ensure(c["text"][c["start"]:c["end"]]==c["focus"], "Invalid quote")
                    historical = api(f"/sessions/turns/{n+1}/sources/{c['ref']}",token=token)
                    sg.ensure(historical["focus"]==c["focus"] and historical["source"]["unit_id"]==c["unit_id"],
                              "Historical source mismatch")
                if label:
                    checked &= any(c["label"]==label for c in citations)
                else:
                    checked &= not citations
                if "{ref}" in question:
                    checked &= bool(citations and citations[0]["unit_id"]==first["unit_id"])
                if expected=="partial_evidence":
                    checked &= bool(choice["partial"] and reply.get("unanswered") and reply["unanswered"] in text)
                if expected=="missing_fact":
                    checked &= choice["partial"] and "emergency" in reply.get("missing",[])
                if case=="切换话题" and n:
                    checked &= "发动机" not in data["session"]["context"].get("root","")
                if case=="序号选择" and n:
                    checked &= (choice.get("conditional") is True and len(citations)==1 and
                                citations[0]["focus"].strip()==citations[0]["text"].strip())
                first = citations[0] if citations else None
                agent = entry.get("agent",{})
                stats = agent.get("inference",{})
                summaries = []
                for step in agent.get("tools",[]):
                    safe = {k:step[k] for k in ("order","tool","by","status","backend","count","roles","guard",
                            "diagnostic","guard_detail","replaces","entity_matches","candidate_ids") if k in step}
                    if "candidate_ids" in safe:
                        ids = safe["candidate_ids"]
                        checked &= len(ids)==len(set(ids)) and len(ids)<=5 and step["tool"]=="search_clauses"
                    if step["status"]=="invalid_args":
                        checked &= bool(step.get("diagnostic",{}).get("code")) and step["backend"]=="none"
                    if step.get("guard")=="invalid_proposal":
                        checked &= bool(step.get("guard_detail",{}).get("code"))
                    summaries.append(safe)
                if addresses:
                    checked &= not (stats.get("chat_stages") or stats.get("embeddings") or stats.get("failed")
                                    or stats.get("rejected_stages"))
                    if label:
                        checked &= len(citations)==1 and citations[0]["title"]==EXPECTED_TITLES[case]
                    if expected=="ambiguous_version":
                        ask = entry.get("clarification",{})
                        checked &= ask.get("slot")=="version" and len(ask.get("options",[]))==2
                if expected in {"ambiguous_goal","ambiguous_document","document_not_found","unresolved_scope"}:
                    checked &= not stats.get("chat_stages") and not stats.get("embeddings")
                result = dict(case=case,turn=n+1,question=text,expected=expected,passed=bool(checked),
                              decision=choice,status=entry["status"],route=entry["action"],
                              failed_calls=stats.get("failed",0),
                              rejected_stages=stats.get("rejected_stages",[]),
                              chat_calls=len(stats.get("chat_stages",[])),embeddings=stats.get("embeddings",0),
                              fallback=agent.get("fallback",False),hops=agent.get("graph_hops",0),
                              tools=summaries,
                              citations=[{k:c[k] for k in ("ref","title","label","start","end")} for c in citations])
                for k in ("clarification","missing","unanswered"):
                    if k in entry:
                        result[k] = entry[k]
                report["results"].append(result)
                print(case,n+1,choice["reason"],"OK" if checked else "CHECK",flush=True)
        finally:
            api("/sessions/current","DELETE",token=token)
    entries = report["results"]
    report.update(cases=len(cases), turns=len(entries), passed=sum(r["passed"] for r in entries),
                  failed_calls=sum(r.get("failed_calls",0) for r in entries),
                  rejected_responses=sum(len(r.get("rejected_stages",[])) for r in entries),
                  chat_calls=sum(r.get("chat_calls",0) for r in entries),
                  embeddings=sum(r.get("embeddings",0) for r in entries))
    return report


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,choices=(18781,18786),default=18786)
    parser.add_argument("--live",action="store_true",help="Submit the fixed examples to the live QA service")
    parser.add_argument("--addresses-only",action="store_true",help="Only check titles, editions and original texts")
    args = parser.parse_args()
    if not args.live:
        parser.error("Use --live only when paid model requests are intended.")
    report = run(args.port, addresses=args.addresses_only)
    prefix = "addresses-" if args.addresses_only else "decisions-"
    path = RETRIEVAL_ROOT/"diagnostics"/(prefix+report["release"]+".json")
    sg.save(path,report)
    print({k:v for k,v in report.items() if k!="results"})
    if report["turns"]!=report["passed"]:
        raise SystemExit("Review unmatched decisions")
