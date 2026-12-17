"""Curated development paths, isolated from the protected answer channel."""
from __future__ import annotations

from collections import defaultdict, deque
import re

import caac_source_graph as sg
from caac_source_graph import ensure

VERSIONS = {
    "start": ("caac-mhgz-20251201_229272:F001:2749719fb76a:U00078",
              "a20b8068e60e5af4c9c85e2705c042fbda0b66818481418a630166114cf63404"),
    "fill": ("caac-gfxwj-20220523_213369:F001:fd9cf306d072:U00028",
             "b4a87f21be3793f0a52473f01ba330cb829e22a3bbb30ed6947efdb1b5155870"),
    "form": ("caac-gfxwj-20220523_213369:F001:fd9cf306d072:U00029",
             "2e08202e7ab2cf4954aed83bd63e494add7ec2e875fdebf8a988327cdb0374c3"),
    "deadline": ("caac-mhgz-20220718_214443:F000:ed10c39ae147:U00017",
                 "7ad7558a296710e096f9ee8b28ee55f57de938bfdbe92cffe842021ca5829b2b"),
    "channel": ("caac-mhgz-20220718_214443:F000:ed10c39ae147:U00020",
                "bdb5af7107ca044c0bff100801ca0eae6b9741c1a2c72c8c8346e6c038a4c5dd"),
    "archive": ("caac-gfxwj-20151102_8274:F001:b95a60b11ff8:U00028",
                "efb76c03fb4bf9c6b20509ccd14a7740a85eb3ac8d20c6e315fe138d9169f05c"),
    "return": ("caac-flfg-20151029_2777:F001:81e3a25cb7a6:U00033",
               "07f5767a13230e1b99fd07febab29b648a8d459585cf96ef2f28e67eea9e99b5"),
    "state": ("caac-flfg-20151029_2777:F001:81e3a25cb7a6:U00032",
              "221b0d8637abf9b42d9cd06441d9a3b71aa8da0686233cc9e48fe46caeff167c"),
}
# This is a miniature retrieval graph with independently addressable quotes on both endpoints.
RULES = (
    ("start", "REFINES_PROCEDURE", "form", "确认为外来物损伤航空器事件且符合报告标准的",
     "分别向“中国民用航空安全信息系统”报送事件信息", ["confirmed", "reportable"]),
    ("form", "SPECIFIES_DEADLINE", "deadline", "按照规定的时限要求",
     "紧急事件按照以下规定报告", ["emergency"]),
    ("deadline", "REFINES_PROCEDURE", "channel", "按规范如实填报民用航空安全信息报告表",
     "民用航空安全信息报告表应当使用中国民用航空安全信息系统上报", []),
    ("return", "REFERS_TO", "state", "本法第二十九条", "使之处于原交付时的状态", []),
)
# These manually chosen QA targets define what to locate, not an independently scored answer set.
PROBES = {
    "signature": ("form", "并由机场管理机构上传签字的《确认表》"),
    "three": ("form", "机场管理机构、航空运输企业和航空器维修单位应当依据《确认表》内容"),
    "reason": ("form", "未上传《确认表》或者《确认表》填写不完整的，应当说明具体原因"),
    "fill": ("fill", "现场确认人员应当填写《外来物损伤航空器信息确认表》"),
    "phone": ("deadline", "事发相关单位应当立即通过电话向事发地监管局报告事件信息"),
    "period": ("deadline", "在事件发生后12小时内（事件发生在我国境内）或者24小时内（事件发生在我国境外）"),
    "fallback": ("channel", "当该系统不可用时，可以使用传真等方式上报"),
    "restore": ("channel", "当系统恢复后3日内，应当使用该系统补报"),
    "archive": ("archive", "技能考核结束后10个工作日内"),
    "retain": ("archive", "保存期为5年"),
    "wear": ("state", "但是合理损耗和经出租人同意的对民用航空器的改变除外"),
    "exception": ("return", "承租人依照合同行使购买民用航空器的权利或者为继续租赁而占有民用航空器的除外"),
}
FIX = dict(confirmed=True, reportable=True, emergency=True, domestic=True, is_atc=False)


def citation(row, text):
    ensure(row["body_text"].count(text)==1, "Nonunique path quote")
    at = row["body_text"].index(text)
    return sg.cite(row, at, at+len(text))


def evidence(db):
    records = {}
    for name, (uid, body_sha) in VERSIONS.items():
        row = sg.get_clause(db, uid)
        ensure(row["body_sha256"]==body_sha, "Unexpected carrier or body")
        records[name] = row
    ensure(records["return"]["doc_version_id"]==records["state"]["doc_version_id"], "Wrong self citation")
    target = db.execute("SELECT target FROM citation_hint WHERE origin=? AND quote=?",
                        (records["return"]["unit_id"],"本法第二十九条")).fetchall()
    ensure([x[0] for x in target]==[records["state"]["unit_id"]], "Unresolved reference")
    edges = []
    for start, rel, end, left, right, conditions in RULES:
        edges.append(dict(start=start, kind=rel, end=end, needs=conditions, review_status="pending",
                          evidence=[citation(records[start],left),citation(records[end],right)]))
    return records, edges


def verify_edge(records, e):
    ensure(e["review_status"]=="pending", "Unexpected review flag")
    for a, rel, b, left, right, needs in RULES:
        if (a,rel,b)==(e["start"],e["kind"],e["end"]):
            ensure(e["needs"]==needs and len(e["evidence"])==2, "Edge scope changed")
            for key, text, evidence_item in zip((a,b),(left,right),e["evidence"],strict=True):
                row = records[key]
                ensure((row["unit_id"],sg.digest(row["body_text"]))==VERSIONS[key] and
                       evidence_item==citation(row,text), "Wrong endpoint or ungrounded quote")
            return
    raise sg.Invalid("Unregistered path")


def search(records, edges, start, end, max_hops):
    ensure(type(max_hops) is int and 0 <= max_hops <= 3, "Invalid path budget")
    ensure(start in records and end in records, "Unknown source")
    adjacency = defaultdict(list)
    for e in edges:
        verify_edge(records,e)
        adjacency[e["start"]].append(e)
    queue = deque([(start,[start],[])])
    matches = []
    while queue:
        node, seen, traversed = queue.popleft()
        if node == end:
            matches.append(traversed)
        elif len(traversed) < max_hops:
            for edge in adjacency[node]:
                if edge["end"] not in seen:
                    queue.append((edge["end"], seen+[edge["end"]], traversed+[edge]))
    return matches


def route(records, edges, start, goal, facts, depth=3, *, official=False):
    ensure(type(facts) is dict and all(v is None or type(v) is bool for v in facts.values()), "Bad facts")
    target, quote = PROBES[goal]
    matches = search(records, edges, start, target, depth)
    block = lambda reason: dict(status=reason, answer=None, official=False)
    if not matches:
        return block("insufficient_path")
    if len(matches)!=1:
        return block("ambiguous_path")
    if official:
        return block("unreviewed")
    path, = matches
    for edge in path:
        if any(facts.get(k) is not True for k in edge["needs"]):
            return block("scope_unconfirmed")
    if target in ("deadline","channel") and facts.get("emergency") is not True:
        return block("scope_unconfirmed")
    if target in ("deadline","channel") and facts.get("is_atc") is not False:
        return block("check_recipient_scope")
    if goal=="period":
        if type(facts.get("domestic")) is not bool:
            return block("missing_jurisdiction")
        # The full sentence stays attached so the second branch never loses its starting event.
        quote = "事发相关单位应当" + quote + "，按规范如实填报民用航空安全信息报告表"
    if goal in ("fallback","restore") and facts.get("outage") is not True:
        return block("outage_unconfirmed")
    if goal=="restore" and facts.get("restored") is not True:
        return block("restoration_unconfirmed")
    item = citation(records[target],quote)
    if goal=="period":
        cue = "我国境内" if facts["domestic"] else "我国境外"
        parts = [part for part in quote.split("或者") if cue in part]
        ensure(len(parts)==1, "Ambiguous location")
        values = re.findall(r"\d+小时内", parts[0])
        ensure(len(values)==1 and "事件发生后" in quote, "Deadline start or value missing")
        result = "事件发生后" + values[0]
    else:
        result = item["span"][2]
    return dict(status="development_only", official=False, answer=result,
                ordered=[start]+[e["end"] for e in path], steps=path, citation=item)


def probes(db):
    records, edges = evidence(db)
    tests = [
        ("谁上传签字的确认表？","start","signature",FIX,1,"机场管理机构上传签字的《确认表》"),
        ("哪些单位分别报送？","start","three",FIX,1,"机场管理机构、航空运输企业和航空器维修单位"),
        ("未上传或未完整填写怎么办？","start","reason",FIX,1,"应当说明具体原因"),
        ("现场由谁填写确认表？","fill","fill",{},0,"现场确认人员应当填写"),
        ("紧急事件最先通过什么方式报告给谁？","start","phone",FIX,2,"立即通过电话向事发地监管局报告"),
        ("境内紧急事件从何时起算填报期限？","start","period",FIX,2,"事件发生后12小时内"),
        ("地点改为境外时呢？","start","period",dict(FIX,domestic=False),2,"事件发生后24小时内"),
        ("系统不可用时有什么备用方式？","start","fallback",dict(FIX,outage=True),3,"可以使用传真"),
        ("系统恢复后何时补报？","start","restore",dict(FIX,outage=True,restored=True),3,"系统恢复后3日内"),
        ("办理归档的起算点和期限是什么？","archive","archive",{},0,"技能考核结束后10个工作日内"),
        ("归档后保存多久？","archive","retain",{},0,"保存期为5年"),
        ("退还状态引用的条文提到什么损耗？","return","wear",{},1,"合理损耗"),
        ("退还要求的两个例外由什么词连接？","return","exception",{},0,"权利或者为继续租赁"),
    ]
    rows = []
    for q,start,goal,facts,depth,expected in tests:
        actual = route(records,edges,start,goal,facts,depth)
        ok = actual["status"]=="development_only" and expected in actual["answer"] and len(actual["steps"])==depth
        blocked = route(records,edges,start,goal,facts,depth,official=True)
        rows.append(dict(question=q, facts=facts, depth=depth, path=actual,
                         checked=ok, protected=blocked["answer"] is None and blocked["status"]=="unreviewed"))
    negatives = [
        ("一跳不足以得出填报期限","period",FIX,1,"insufficient_path"),
        ("两跳不足以得出补报方式","restore",dict(FIX,outage=True,restored=True),2,"insufficient_path"),
        ("无法确认外来物损伤","signature",dict(FIX,confirmed=None),1,"scope_unconfirmed"),
        ("未满足报告标准","period",dict(FIX,reportable=False),2,"scope_unconfirmed"),
        ("缺少紧急事件分类","period",dict(FIX,emergency=None),2,"scope_unconfirmed"),
        ("缺少发生地","period",dict(FIX,domestic=None),2,"missing_jurisdiction"),
        ("涉及空管特别情形","phone",dict(FIX,is_atc=True),2,"check_recipient_scope"),
        ("不能确认系统停用","fallback",FIX,3,"outage_unconfirmed"),
        ("尚未确认系统恢复","restore",dict(FIX,outage=True),3,"restoration_unconfirmed"),
    ]
    checks = []
    for q,goal,facts,depth,want in negatives:
        actual = route(records,edges,"start",goal,facts,depth)
        checks.append(dict(question=q, actual=actual, wanted=want,
                           checked=actual["status"]==want and actual["answer"] is None))
    return dict(source_count=len(records), edge_count=len(edges), positive=rows, negative=checks)
