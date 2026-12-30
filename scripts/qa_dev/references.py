"""Retain only bounded citation handles. Re-read and validate the original on each follow-up."""
import re

from caac_source_graph import digest, ensure, span
from . import answer

LABEL = r"第[〇零一二三四五六七八九十百千万0-9.]+条"
REFERENCE = re.compile(r"(?<![A-Z0-9])E\d+(?![A-Z0-9])", re.I)
ORDINAL = re.compile(r"第([一二三四五六七八九\d]+)(?:个|份|处|项)(?:引用|来源|依据|文件|条款|证据)?")
ORDINAL_REQUEST = re.compile(r"(?:请|看|选|我要|我想|给我|就|一下|的|原文|全文|出处|依据|来源|呢|吧|引用)*")
REQUEST = re.compile(r"请|麻烦|能否|能不能|帮我|把|我想|再|给我|查看|看一下|看看|看|给出|显示|打开|出示|提供|列出|展示|定位|查阅")
SOURCE = re.compile(
    r"(?:它|其|这|该|对应|刚才|上一轮|上条|这条|上述|前面|引用|具体|相关|完整|的|条文|条款|法律|法规)*"
    r"(?:原文|全文|出处|依据|证据|来源|哪一?条|哪份文件|第几条|条文内容|(?:完整|全部)(?:条文|条款|正文|内容))"
    r"(?:在哪(?:里)?|是(?:哪一?条|什么|哪份文件)?|是什么|呢|吗|给我|看一下|看看|啊|一下|怎么写的)*"
)


def result(status, message, **fields):
    return dict(status=status, answer=message, authority="development", published=False,
                citations=[], paths=[], **fields)


def excerpt(row, ref, start=0, end=None, *, origin="context"):
    body = row["span"][2]
    ensure(row["span"][:2] == [0,len(body)] and digest(body) == row["body_sha256"],
           "Original clause changed")
    end = len(body) if end is None else end
    focus = span(body,start,end,body[start:end])[2]
    return dict(ref=ref, unit_id=row["unit_id"], title=row["title"], label=row["label"],
                url=row["url"], text=body, focus=focus, start=start, end=end, origin=origin)


def handles(corpus, citations):
    ensure(len(citations) <= 5, "Too many references")
    refs = []
    for c in citations:
        r = corpus.clause(c["unit_id"])
        ensure(re.fullmatch("E[1-5]", c["ref"]) and
               not any(x["ref"] == c["ref"] for x in refs), "Duplicate reference")
        expected = excerpt(r, c["ref"], c["start"], c["end"], origin=c["origin"])
        ensure(c == expected, "Citation is not grounded in the current snapshot")
        refs.append(dict(ref=c["ref"], unit_id=c["unit_id"], title=c["title"], label=c["label"],
                         version=r["doc_version_id"], sha=r["body_sha256"], file=r["file_sha256"],
                         start=c["start"], end=c["end"], quote_sha=digest(c["focus"])))
    return refs


def read(corpus, handle):
    r = corpus.clause(handle["unit_id"])
    ensure((r["unit_id"],r["doc_version_id"],r["body_sha256"],r["file_sha256"]) ==
           (handle["unit_id"],handle["version"],handle["sha"],handle["file"]),
           "Stale reference")
    c = excerpt(r, handle["ref"], handle["start"], handle["end"])
    ensure(digest(c["focus"]) == handle["quote_sha"], "Quoted range changed")
    return r


def looks_like_source(message):
    text = re.sub(r"[\s，,、。！？!?：:【】\[\]]", "", message)
    if REFERENCE.fullmatch(text):
        return True
    if ORDINAL.search(text) and ORDINAL_REQUEST.fullmatch(ORDINAL.sub("",text)):
        return True
    text = REFERENCE.sub("", text)
    start = 0
    while m := REQUEST.match(text, start):
        start = m.end()
    return bool(SOURCE.fullmatch(text, start))


def choose(context, turn):
    """Do not resolve a vague pronoun to the highest-ranked clause among several."""
    refs = context.get("refs", [])
    ids = {x.upper() for x in REFERENCE.findall(turn.message)}
    for ordinal in ORDINAL.findall(turn.message):
        # Ordinal refers to display order. E3 can be second if the selector skipped E2.
        index = "一二三四五".find(ordinal) if len(ordinal)==1 else -1
        if ordinal.isdecimal():
            index = int(ordinal)-1
        ids.add(refs[index]["ref"] if 0 <= index < len(refs) else "unresolved")
    if turn.ref:
        ids.add(turn.ref)
    labels = set(re.findall(LABEL, turn.message))
    titles = re.findall(r"《([^》]+)》", turn.message)
    if not ids and not labels and not titles and context.get("focus"):
        ids.add(context["focus"])
    candidates = [h for h in refs if (not ids or h["ref"] in ids)
                  and (not labels or h["label"] in labels)
                  and (not titles or any(t in h["title"] for t in titles))]
    if len(candidates) == 1 and max(len(ids),len(labels),len(titles)) <= 1:
        return candidates[0], None
    if not refs:
        return None, result("clarify", "当前话题还没有可回查的引用，请先提供问题或文件及条号。")
    choices = [dict(ref=r["ref"], title=r["title"], label=r["label"]) for r in refs]
    message = "请指定一条当前话题的引用。" + "、".join(
        f'{r["ref"]}《{r["title"]}》{r["label"]}' for r in refs)
    return None, result("clarify", message, choices=choices)


def original(corpus, handle):
    row = read(corpus, handle)
    c = excerpt(row, handle["ref"], origin="source")
    return result("source_only", answer.compose("source_only", [c], [])) | dict(
        citations=[c], sources={c["ref"]:row}, highlighted=[handle["start"],handle["end"]])
