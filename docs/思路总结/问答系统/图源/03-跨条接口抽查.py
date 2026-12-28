"""Repeat public development queries. Standard library only. No remote hosts or model calls."""
from argparse import ArgumentParser
from http.client import HTTPConnection
import json
from statistics import median

FILING = "《公共航空危险品运输地面服务代理人备案管理办法》第十四条"
SMOKE = "《民用机场和民用航空器内禁止吸烟的规定》第十二条"
EVENT = "《运输机场运行安全管理规定》第七十六条"
FACTS = dict(confirmed=True,reportable=True,emergency=True,is_atc=False,domestic=True)
CASES = [
    (dict(start=FILING,hops=1),["第十四条","第八十三条"],1),
    (dict(start=FILING,hops=2,focus="备案材料"),["第十四条","第八十三条","第四十七条"],4),
    (dict(start="《民用航空危险品运输管理规定》第八十三条第（三）项",hops=1),["第八十三条","第四十七条"],1),
    (dict(start=SMOKE,hops=3),["第十二条","第九条","第五条","第三条"],1),
    (dict(start=EVENT,hops=2,facts=FACTS),["第七十六条","第二十八条","第十四条"],1),
    (dict(start=EVENT,hops=3,facts=FACTS),["第七十六条","第二十八条","第十四条","第十七条"],1),
    (dict(start=EVENT,hops=3,facts=FACTS|{"emergency":False}),["第七十六条","第二十八条","第十五条","第十七条"],1),
]
STOPS = [
    (dict(start=FILING,hops=3),"insufficient_path"),
    (dict(start=FILING,hops=2,relations=["SPECIFIES_DEADLINE"]),"insufficient_path"),
    (dict(start="第十四条",hops=2),"clarify"),
    (dict(start=EVENT,hops=2),"clarify"),
    (dict(start=EVENT,hops=2,facts=FACTS|{"reportable":False}),"scope_mismatch"),
    (dict(start=EVENT,hops=2,facts=FACTS|{"is_atc":True}),"scope_mismatch"),
]


def read(client,params):
    client.request("POST","/paths",json.dumps(params),{"Content-Type":"application/json"})
    response = client.getresponse()
    assert response.status==200,response.status
    result = json.loads(response.read())
    assert result["published"] is False and result["authority"]=="development"
    return result


def verify(client):
    successful,stopped,versions = [],[],set()
    for params,labels,total in CASES:
        elapsed = []
        signatures = set()
        for _ in range(5):
            result = read(client,params)
            versions.add(result["link_release"])
            search = result["search"]
            assert result["status"]=="source_only" and search["total"]==total
            assert search["queries"]==params["hops"]
            path, = result["paths"]
            assert path["source"]=="neo4j_cross" and path["review"]=="pending"
            order = [path["unit_id"]]
            rows = {r["unit_id"]:r for r in result["sources"].values()}
            for step in path["steps"]:
                assert step["source"]==order[-1] and step["target"] not in order
                order.append(step["target"])
                for key,value in step["conditions"].items():
                    assert params["facts"][key] is value
                for item in step["evidence"]:
                    row = rows[item["unit_id"]]
                    a,b,text = item["span"]
                    assert row["span"][2][a:b]==text and row["doc_version_id"]==item["version"]
                    assert all(row[k]==item[k] for k in ("file_sha256","body_sha256"))
            assert [rows[uid]["label"] for uid in order]==labels
            signatures.add(tuple(result["path_keys"]))
            elapsed.append(search["elapsed_ms"])
        assert len(signatures)==1
        successful.append(dict(request=params,labels=labels,paths=total,steps=search["queries"],
                               conditions_excluded=search["excluded_by_facts"],scope_stops=search["scope_stops"],
                               selected=list(signatures.pop()),server_ms=elapsed,median_ms=median(elapsed)))
    for params,wanted in STOPS:
        result = read(client,params)
        versions.add(result["link_release"])
        assert result["status"]==wanted and not result["citations"] and not result["paths"]
        stopped.append(dict(request=params,status=wanted))
    assert len(versions)==1
    return dict(link_release=versions.pop(),published=False,requests=len(CASES)*5+len(STOPS),
                positive=successful,negative=stopped)


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--preview",action="store_true")
    args = parser.parse_args()
    http = HTTPConnection("127.0.0.1",18783 if args.preview else 18781,timeout=12)
    try:
        print(json.dumps(verify(http),ensure_ascii=False,indent=2))
    finally:
        http.close()
