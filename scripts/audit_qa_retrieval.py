"""Development diagnostics, not an independent evaluation or legal applicability test."""
from argparse import ArgumentParser
from contextlib import closing
import os

from dotenv import dotenv_values
import caac_source_graph as sg
from qa_dev import answer
from qa_dev.corpus import MODEL, RESERVE
from qa_dev.cross_route import active_catalog
from qa_dev.development import DevelopmentCorpus, RETRIEVAL_ROOT
from qa_dev.development_index import DevelopmentIndex
from qa_dev.provider import Models
from qa_dev.vector_cache import VectorCache

# The examples are fixed and public. Never accept or persist a user's session or free-text search.
QUERIES = [
    ("发动机异常", "飞机在飞行中发生发动机异常怎么办", "发动机"),
    ("飞行中发动机失效", "飞行中发动机失效", "发动机失效"),
    ("体检证件", "驾驶员体检合格证有效期怎么算", "体检合格证"),
    ("行李延误", "托运行李因非旅客原因延误，旅客要求直接送达，承运人有哪些处理方式？", "行李"),
    ("搬移演练", "残损航空器搬移综合性演练由谁组织，至少多久组织一次？", "演练"),
    ("无人机登记", "无人驾驶航空器实名登记", "登记"),
    ("跑道安全", "跑道侵入", "跑道侵入"),
    ("航班服务", "航班延误，餐食和住宿如何安排？", "延误"),
    ("事件报告", "签字确认表由谁上传？", "确认表"),
    ("指定条号", "《大型飞机公共航空运输承运人运行合格审定规则》第121.561条原文", "发动机"),
]


def run(corpus, index, models):
    catalog = active_catalog()
    sg.ensure(corpus.rows.keys() == catalog.rows.keys(), "Corpus differs from development allowlist")
    sg.ensure(set(corpus.rows) == {p["unit_id"] for p in corpus.pieces.values()}, "Uncovered clauses")
    with closing(sg.readonly(index.cache_path)) as db:
        stats = VectorCache(db, initialize=False).stats()
    ids = sorted(corpus.rows)
    report = dict(release=corpus.release, pilot_release=corpus.pilot.release,
                  reserved_sha256=sg.file_sha(RESERVE), uid_sha256=sg.digest(sg.pack(ids)),
                  clauses=len(ids), pieces=len(corpus.pieces), pilot_clauses=len(corpus.pilot.rows),
                  sources=len({r["source_id"] for r in corpus.rows.values()}),
                  files=len({r["doc_version_id"] for r in corpus.rows.values()}),
                  model=MODEL, embedding_build=stats, results=[])
    vectors = models.embed([q for _,q,_ in QUERIES])
    for (topic, query, term), vector in zip(QUERIES, vectors, strict=True):
        anchors, problem = answer.anchor(query, corpus)
        sg.ensure(not problem, "Unexpected ambiguity")
        allowed = set(anchors) if anchors else None
        hits, trace = index.retrieve(query, vector, allowed=allowed)
        sg.ensure(len({h["unit_id"] for h in hits}) == len(hits), "Duplicate hit")
        sg.ensure(hits and trace["vector_count"] and trace["keyword_count"], "Missing retrieval channel")
        if allowed:
            sg.ensure({h["unit_id"] for h in hits} <= allowed, "Citation drift")
        def count_term(uids):
            return sum(term in corpus.rows[u]["body_text"] for u in uids)
        candidates = []
        for h in hits[:5]:
            uid = h["unit_id"]
            row = corpus.clause(uid)
            sg.ensure(row["body_sha256"] == sg.digest(row["span"][2]), "Unverified candidate")
            candidates.append(dict(title=row["title"], label=row["label"], uid=uid,
                                   vector=h.get("vector"), keyword=h.get("keyword"),
                                   contains_term=bool(count_term([uid]))))
        report["results"].append(dict(topic=topic, query=query, term=term, counts=trace,
            pilot_contains=count_term(corpus.pilot.rows), development_contains=count_term(ids),
            first_five_contains=sum(h["contains_term"] for h in candidates), top=candidates))
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Embed fixed examples once if absent")
    args = parser.parse_args()
    if os.name != "nt":
        os.umask(0o077)
    corpus = DevelopmentCorpus()
    index = DevelopmentIndex(corpus)
    index.open()
    models = Models(dotenv_values(sg.ROOT/".env"), live=args.live, cache=True, limit=1,
                    root=RETRIEVAL_ROOT/"diagnostics")
    try:
        report = run(corpus, index, models)
        sg.save(RETRIEVAL_ROOT/"diagnostics"/(corpus.release+".json"), report)
        for item in report["results"]:
            print(item["topic"], item["first_five_contains"], "/", len(item["top"]),
                  item["top"][0]["title"], item["top"][0]["label"])
        print("query calls", models.stats()["embeddings"])
    finally:
        models.close()


if __name__=="__main__":
    main()
