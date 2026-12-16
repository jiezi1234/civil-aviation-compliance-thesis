"""Offline input planner for article v1. No credentials, model calls or database writes."""
import hashlib
import json
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/caac"
DB = DATA / "articles-v1-2026-12-15/corpus.sqlite3"
DEV = ROOT / "docs/思路总结/知识图谱/附件/04-试抽取开发样本.jsonl"
OUT = DATA / "input-plan-v1"
SHORT, WINDOW, MAX_BATCH = 90, 700, 3  # exploratory character counts, not token limits
NUMBER = r"[一二三四五六七八九十百千〇零两0-9０-９]+(?:[.．][0-9０-９]+)*"
ARTICLE = r"第\s*" + NUMBER + r"\s*条"
ARTICLES = re.compile(ARTICLE)
LIST = re.compile(r"\s*(?:的\s*)?" + ARTICLE + r"(?:\s*[、及和]\s*" + ARTICLE + r")*")
INTERNAL = re.compile(r"本(?:法|条例|规定|办法|规则|细则|部|规章|标准)")
BOOK = re.compile(r"《([^《》\n]{1,100})》")
ALIAS = re.compile(r"《([^《》\n]{2,65})》[（(][^。；（）()\n]{0,40}?以下简称[：:\s]*《([^《》\n]{1,25})》[）)]")
RISK = re.compile(r"前[款条项]|上述|下列|本[款条章]|该|其|分别|共同|或|并[由处]|除外|除非|但是|"
                  r"罚款|违反|废止|修改|修订|替代|取代|以下简称|下称|如下|[；;：:《\n]|"
                  r"(?:应当|不得|必须|可以|禁止).*(?:应当|不得|必须|可以|禁止)|\d\s*(?:个)?(?:工作日|日|小时|年)")
# Keep nested numeric items and lettered/Chinese paragraphs intact where possible.
MARK = re.compile(r"(?m)^(?:[（(](?:[一二三四五六七八九十百]+|[a-z]|[0-9０-９]+)[）)]|第[一二三四五六七八九十百]+款)")
SPECIAL_REF = re.compile(r"第\s*[0-9０-９]+[.．]\s*[0-9０-９]+(?:[（(][a-z][）)])?\s*条(?:至\s*[0-9０-９.．]+\s*条)?")


def norm(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))


def excerpt(row, a, b, role):
    return dict(unit_id=row["unit_id"], role=role, start=a, end=b, text=row["body_text"][a:b])


def ranges(text):
    """Partition, never rewrite, source text. Route unsafe splits to a reviewer."""
    start = 0
    marks = [m.start() for m in MARK.finditer(text)]
    sentences = [m.end() for m in re.finditer(r"[。；！？]\s*", text)]
    while len(text) - start > WINDOW:
        end = start + WINDOW
        cut = next((max(points) for candidates in (marks, sentences)
                    if (points := [i for i in candidates if start+WINDOW//3 < i <= end])), None)
        if cut is None:
            yield start, len(text), True
            return
        yield start, cut, cut not in marks
        start = cut
    yield start, len(text), False


def lead(row, start):
    if not start:
        return []
    t = row["body_text"]
    first = t.find("\n")
    if not 0 < first < min(200, start):
        return []
    refs = [excerpt(row, 0, first, "article_opening")]
    # For (1)...(n), carry the closest parent paragraph before the numeric items.
    if re.match(r"[（(][0-9０-９]+[）)]", t[start:]):
        parents = list(re.finditer(r"(?m)^[（(][a-z一二三四五六七八九十百]+[）)]", t[:start]))
        if parents:
            a = parents[-1].start()
            # An embedded (a) introduces only the first run of numbered items.
            part_a = re.search(r"[（(]a[）)]", t[:first])
            if part_a:
                refs = [excerpt(row, 0, part_a.start(), "article_heading")] if part_a.start() else []
            m = re.search(r"(?m)^[（(][0-9０-９]+[）)]", t[a:start])
            b = a + m.start() if m else start
            if a and b-a <= 240:
                refs.append(excerpt(row, a, b, "parent_opening"))
    return refs


def index(rows):
    articles, aliases, titles = defaultdict(list), defaultdict(list), defaultdict(set)
    for x in rows:
        v = x["doc_version_id"]
        articles[v, norm(x["label"])].append(x)
        title = re.sub(r"（[0-9]{4}年[^）]*）$", "", x["title"])
        titles[title].add(v)
        for m in ALIAS.finditer(x["body_text"]):
            aliases[v, m[2]].append(excerpt(x, m.start(), m.end(), "alias_definition"))
    # "前条" is resolvable only if consecutive numbering is verified on both sides.
    previous = {}
    for x, y in zip(rows, rows[1:]):
        if x["doc_version_id"] == y["doc_version_id"] and consecutive(x, y):
            previous[y["unit_id"]] = x
    return articles, aliases, titles, previous


def context(row, indexes):
    """Only unique local references may supply read-only supporting text."""
    articles, aliases, titles, previous = indexes
    v, t = row["doc_version_id"], row["body_text"]
    extra, hints = {}, []
    for m in re.finditer("前条|上一条",t):
        prior = previous.get(row["unit_id"])
        hints.append(dict(kind="previous_article", mention=m[0], start=m.start(),
                          candidates=[prior["unit_id"]] if prior else []))
        if prior and len(prior["body_text"]) <= WINDOW:
            extra[prior["unit_id"],0,"article"] = excerpt(prior,0,len(prior["body_text"]),"cited_article")
    for m in INTERNAL.finditer(t):
        labels = LIST.match(t, m.end())
        if not labels:
            continue
        for label in ARTICLES.findall(labels[0]):
            targets = [x for x in articles.get((v, norm(label)), ()) if x["unit_id"] != row["unit_id"]]
            hints.append(dict(kind="same_version", mention=t[m.start():labels.end()], start=m.start(),
                              label=label, candidates=[x["unit_id"] for x in targets]))
            if len(targets) == 1 and len(targets[0]["body_text"]) <= WINDOW:
                x = targets[0]
                extra[x["unit_id"], 0, "article"] = excerpt(x, 0, len(x["body_text"]), "cited_article")
    for m in BOOK.finditer(t):
        definitions = aliases.get((v, m[1]), ())
        if len(definitions) == 1:
            ref = definitions[0]
            if ref["unit_id"] != row["unit_id"]:
                extra[ref["unit_id"], ref["start"], "alias"] = ref
            continue
        matches = sorted(titles.get(m[1], set()) - {v})
        labels = LIST.match(t, m.end())
        end = labels.end() if labels else m.end()
        hints.append(dict(kind="title_or_material", mention=t[m.start():end], start=m.start(),
                          labels=ARTICLES.findall(t[m.end():end]), candidate_document_versions=matches,
                          status="verify_version" if matches else "unresolved_title_or_material"))
    for m in SPECIAL_REF.finditer(t):
        if m.start() and not any(h["start"] <= m.start() < h["start"]+len(h["mention"]) for h in hints):
            hints.append(dict(kind="verify_number_or_range", mention=m[0], start=m.start()))
    return list(extra.values()), hints


def ordinal(label):
    s = norm(label)
    if not ARTICLES.fullmatch(s):
        return None
    value, scale = s[1:-1], 0
    if value.isdecimal():
        return int(value)
    if not re.fullmatch("[零〇一二三四五六七八九十百千]+",value):
        return None
    unit = 0
    for c in value:
        if c in "十百千":
            scale += (unit or 1) * {"十":10, "百":100, "千":1000}[c]
            unit = 0
        else:
            unit = int(unicodedata.numeric(c))
    return scale + unit


def consecutive(a, b):
    n = ordinal(a["label"])
    return n is not None and ordinal(b["label"]) == n + 1


def adjacent(a, b):
    # Do not infer adjacency from JSONL order. Some recovered rows have appended IDs.
    if (a["doc_version_id"], a["heading_path"]) != (b["doc_version_id"], b["heading_path"]):
        return False
    return (bool(json.loads(a["heading_path"])) and consecutive(a,b)
            and not a["candidate_id"] and not b["candidate_id"]
            and int(a["unit_id"].rsplit(":U", 1)[1])+1 == int(b["unit_id"].rsplit(":U", 1)[1]))


def plan(rows, indexes):
    batch = []
    for row in rows:
        t = row["body_text"]
        contexts, hints = context(row, indexes)
        simple = len(t) <= SHORT and not contexts and not hints and not RISK.search(t)
        if batch and (not simple or len(batch) >= MAX_BATCH or not adjacent(batch[-1], row)):
            yield pack(batch)
            batch = []
        if simple:
            batch.append(row)
            continue
        linked = {item["unit_id"] for item in contexts if item["role"]=="cited_article"}
        unresolved = any(h["kind"] in ("previous_article", "same_version")
                         and (len(h["candidates"]) != 1 or h["candidates"][0] not in linked)
                         for h in hints)
        for a, b, unsafe in ranges(t):
            support = lead(row, a)
            targets = [excerpt(row, a, b, "target")]
            flags = []
            if unsafe or (a and not support):
                flags.append("check_boundary")
            if unresolved:
                flags.append("unresolved_internal_reference")
            if len(t) <= WINDOW:
                support.extend(contexts)
            elif contexts:
                flags.append("review_context_scope")
            if sum(len(x["text"]) for x in support) > WINDOW:
                flags.append("context_too_long")
                support = []
            # Citation hints belong to stage 2, never assert links from proximity.
            refs = [h for h in hints if a <= h["start"] < b]
            if any(h["start"] + len(h["mention"]) > b for h in refs):
                flags.append("check_citation_boundary")
            mode = "split" if len(t)>WINDOW else ("context" if support else "single")
            yield dict(mode=mode, targets=targets, context_only=support,
                       review=flags, stage2_hints=refs)
    if batch:
        yield pack(batch)


def pack(rows):
    return dict(mode="batch" if len(rows)>1 else "single",
                targets=[excerpt(x, 0, len(x["body_text"]), "target") for x in rows],
                context_only=[], review=[], stage2_hints=[])


def audit(rows, jobs, source):
    positions = defaultdict(int)
    counts, flags, sizes = Counter(), Counter(), Counter()
    for i, job in enumerate(jobs, 1):
        job["job_id"] = f"J{i:05d}"
        counts[job["mode"]] += 1
        flags.update(job["review"])
        if job["mode"] == "batch":
            members = [source[x["unit_id"]] for x in job["targets"]]
            assert 2 <= len(members) <= MAX_BATCH
            assert all(adjacent(x,y) for x,y in zip(members, members[1:]))
            sizes[len(members)] += 1
        for seg in job["targets"] + job["context_only"]:
            x = source[seg["unit_id"]]
            assert 0 <= seg["start"] < seg["end"] <= len(x["body_text"])
            assert x["body_text"][seg["start"]:seg["end"]] == seg["text"]
            if seg["role"] == "target":
                assert positions[x["unit_id"]] == seg["start"]
                positions[x["unit_id"]] = seg["end"]
                seg.update(label=x["label"], title=x["title"], body_sha256=x["body_sha256"],
                           doc_version_id=x["doc_version_id"])
            else:
                assert x["doc_version_id"] == job["targets"][0]["doc_version_id"]
        for hint in job["stage2_hints"]:
            x = source[job["targets"][0]["unit_id"]]
            assert x["body_text"].startswith(hint["mention"], hint["start"])
    assert dict(positions) == {x["unit_id"]:len(x["body_text"]) for x in rows}
    return dict(articles=len(rows), windows=len(jobs), modes=dict(counts),
                batches_by_size=dict(sizes), review_windows=sum(bool(j["review"]) for j in jobs),
                review_flags=dict(flags), citation_hints=sum(len(j["stage2_hints"]) for j in jobs),
                source_characters=sum(positions.values()))


def pilot_checks(jobs, ids):
    def jobs_for(key):
        return [j for j in jobs if any(t["unit_id"] == ids[key] for t in j["targets"])]
    assert all(jobs_for(k)[0]["mode"]=="single" for k in ("D22","D31"))
    for a, b in [("D52","D51"), ("D54","D53")]:
        [j] = jobs_for(a)
        assert j["mode"] == "context" and j["context_only"][0]["unit_id"]==ids[b]
    [form] = jobs_for("D21")
    assert any("以下简称《确认表》" in x["text"] for x in form["context_only"])
    parts = jobs_for("D35")
    assert len(parts)>1 and not any(j["review"] for j in parts)
    assert any("25.810(a)" in h["mention"] for j in parts for h in j["stage2_hints"])
    assert len(jobs_for("D61")[0]["stage2_hints"][0]["candidate_document_versions"])>1
    assert not jobs_for("D62")[0]["stage2_hints"][0]["candidate_document_versions"]
    assert [h["labels"] for h in jobs_for("D65")[0]["stage2_hints"]]==[["第三条","第七十四条"],["第三十五条"]]
    assert all("(a)" not in p["text"] for p in parts[-1]["context_only"])


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to check the plans")
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(x) for x in db.execute("SELECT * FROM units ORDER BY doc_version_id, unit_id")]
    source = {x["unit_id"]:x for x in rows}
    assert len(rows)==len(source)==18222
    for x in rows:
        assert hashlib.sha256(x["body_text"].encode()).hexdigest()==x["body_sha256"]
    dev = [json.loads(line) for line in DEV.read_text(encoding="utf8").splitlines()]
    ids = {x["sample_id"]: x["unit_id"] for x in dev}
    assert len(set(ids.values()))==len(ids)==len(dev)==30
    assert all(x["body_text"]==source[x["unit_id"]]["body_text"] for x in dev)
    indexes = index(rows)
    pilot = [source[uid] for uid in sorted(ids.values())]
    jobs = list(plan(pilot, indexes))
    # Independent controls: the 30 deliberately challenging examples form no short batch.
    controls = [source[f"caac-flfg-20151029_2777:F001:81e3a25cb7a6:U{n:05d}"]
                for n in (3,4,75,76,77)]
    packed = list(plan(controls, indexes))
    whole = list(plan(rows, indexes))
    summary = dict(settings=dict(short=SHORT, window=WINDOW, batch_size=MAX_BATCH),
                   development=audit(pilot,jobs,source),
                   batch_controls=audit(controls,packed,source),
                   corpus=audit(rows,whole,source))
    flagged = []
    for j in whole:
        if j["review"]:
            for t in j["targets"]:
                flagged.append(dict(unit_id=t["unit_id"], label=t["label"], start=t["start"],
                                    end=t["end"], reasons=j["review"]))
    summary["corpus"]["flagged_articles"] = len({x["unit_id"] for x in flagged})
    assert [len(j["targets"]) for j in packed] == [2,3]
    assert not set(ids.values()) & {x["unit_id"] for x in controls}
    pilot_checks(jobs, ids)
    OUT.mkdir(exist_ok=True)
    for item in packed:
        item["job_id"] = "B" + item["job_id"][1:]
    for name, items in [("开发输入计划",jobs),("合批对照计划",packed),("输入边界与引用提示",flagged)]:
        with (OUT/(name+".jsonl")).open("w",encoding="utf8",newline="\n") as f:
            for job in items:
                f.write(json.dumps(job, ensure_ascii=False, separators=(",",":"))+"\n")
    (OUT/"离线统计.json").write_bytes((json.dumps(summary, ensure_ascii=False, indent=2)+"\n").encode())
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
