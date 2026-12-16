"""Publish the 2026-12-15 reviewed article set. Never mutate raw or review data."""
import csv
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from caac_quality import BASE, chunks, digest, tag

OLD = BASE.parent / "review4-2026-12-15"
OUT = BASE.parent / "articles-v1-2026-12-15"
WEB = "caac-flfg-20151029_2784:F000:d61fb0de9050"
PDF = "caac-gfxwj-20151102_8274:F001:b95a60b11ff8"
LABELS = ["第" + n + "条" for n in "一 二 三 四 五 六 七 八 九 十 十一 十二 十三 十四 十五 十六 十七 十八 十九 二十".split()]
# Stable suffix after each version's last raw ID. Raw offsets are [start,end)
# in units.body_text BEFORE restoring the broken PDF font mapping.
SPLITS = [
    # doc, article, new ID, raw ID, start, end, page, chapter
    (WEB, 6, 12, 6, 72, 112, None, None),
    (PDF, 2, 21, 3, 82, 123, 3, "第一章"),
    (PDF, 3, 22, 3, 123, 191, 3, "第一章"),
    (PDF, 6, 23, 6, 7, 159, 4, "第二章"),
    (PDF, 8, 24, 7, 57, 110, 4, "第二章"),
    (PDF, 12, 25, 11, 89, 176, 5, "第三章"),
    (PDF, 13, 26, 11, 176, 265, 5, "第三章"),
    (PDF, 16, 27, 13, 112, 151, 6, "第三章"),
    (PDF, 18, 28, 14, 35, 141, 6, "第三章"),
    (PDF, 20, 29, 16, 2, 17, 6, "第四章"),
]
# Visual checks against original PDF pages 5 and 6.
FIX = {"第十三条": ("技能考核应当在不影响", "技能考核应在不影响"),
       "第十七条": ("按照规定对技能考核", "按照规定为技能考核")}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path, expected=None):
    if expected and sha(path) != expected:
        raise ValueError(f"Snapshot changed: {path}")
    with path.open(encoding="utf8") as f:
        yield from map(json.loads, f)


def uid(version, number):
    return f"{version}:U{number:05d}"


def prepare(raw):
    rows = list(read(OLD / "合并试抽取.jsonl", "07e9bab5f31179fb1f0e5c8c4c91749078970eabbd091c14b8465824024433a4"))
    candidates = list(read(OLD / "单列找回条文.jsonl", "6bb8cf977f1457332484615fab4c96f859b36a87b89fc096d30d308b1e483cfb"))
    assert len(rows) == 18212 and len(candidates) == 10
    found = {(x["doc_version_id"], x["label"]): x for x in candidates}
    by_doc = {v: [x for x in rows if x["doc_version_id"] == v] for v in (WEB, PDF)}
    for group in by_doc.values():
        assert sha(BASE / group[0]["path"]) == group[0]["file_sha256"]
    added = []
    for v, number, new, parent, a, b, page, chapter in SPLITS:
        x = found.pop((v, LABELS[number - 1]))
        source = raw.execute("SELECT * FROM evidence WHERE unit_id=?", (uid(v, parent),)).fetchone()
        assert not raw.execute("SELECT 1 FROM units WHERE unit_id=?", (uid(v, new),)).fetchone()
        for k in ("source_id", "doc_version_id", "path", "file_sha256", "url", "title"):
            assert x[k] == source[k] == by_doc[v][0][k]
        assert x["page_start"] == x["page_end"] == page
        s = source["body_text"]
        assert digest(s) == source["body_sha256"] and 0 <= a < b <= len(s)
        assert digest(x["body_text"]) == x["body_sha256"] and x["body_text"].startswith(x["label"])
        if page:
            assert source["page_start"] <= page <= source["page_end"]
            assert s[a] == "第" and s[b - 1] == "Ⱦ"
        else:
            fifth = next(y for y in by_doc[v] if y["label"] == "第五条")
            assert fifth["body_text"] == s[:a] and x["body_text"] == s[a:b] and b == len(s)
        r = dict(x)
        for k in ("catalog_status", "catalog_code", "section", "flags", "member", "publication_url"):
            r[k] = source[k]
        r.update(unit_id=uid(v, new), source_unit_ids=[source["unit_id"]],
                 source_body_sha256=source["body_sha256"], heading_path=[chapter] if chapter else [],
                 raw_start=a, raw_end=b, raw_slice_sha256=digest(s[a:b]),
                 alternate_ids=[], development_sample=None, edit="漏切恢复，" + x["evidence"])
        added.append(r)
        by_doc[v].append(r)
    assert not found
    corrections = []
    for r in by_doc[PDF]:
        if r["label"] in FIX:
            old, new = FIX[r["label"]]
            before = r["body_text"]
            assert before.count(old) == 1
            r["body_text"] = before.replace(old, new)
            r["body_sha256"] = digest(r["body_text"])
            r["edit"] += f"。按第{r['page_start']}页更正「{old}」为「{new}」"
            corrections.append(dict(unit_id=r["unit_id"], label=r["label"], page=r["page_start"],
                                    before=before, after=r["body_text"], file_sha256=r["file_sha256"]))
    assert len(corrections) == 2
    for v, group in by_doc.items():
        group.sort(key=lambda x: LABELS.index(x["label"]))
        assert [x["label"] for x in group] == LABELS[:11 if v == WEB else 20]
        for r in group:
            r["chunks"] = list(chunks(r))
    # Keep the order of unrelated articles, group both repaired documents in reading order.
    output = []
    for r in rows:
        v = r["doc_version_id"]
        if v in (WEB, PDF):
            output.extend(by_doc.pop(v, []))
        else:
            output.append(r)
    return output, added, corrections

def publish(folder, rows, added, corrections):
    with (folder / "条文集.jsonl").open("w", encoding="utf8", newline="\n") as f:
        for r in rows:
            f.write(encode(r) + "\n")
    (folder / "原页更正.jsonl").write_bytes("".join(encode(c) + "\n" for c in corrections).encode())
    with (folder / "入集映射.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["候选ID", "正式单元ID", "文件名", "条号", "章", "原单元ID", "原文起点",
                         "原文终点不含", "原件页码", "文件哈希", "正文哈希", "链接"])
        for x in added:
            writer.writerow([x["candidate_id"], x["unit_id"], x["title"], x["label"],
                             "".join(x["heading_path"]), x["source_unit_ids"][0], x["raw_start"],
                             x["raw_end"], x["page_start"], x["file_sha256"], x["body_sha256"], x["url"]])
    # Search projection compatible with caac_search. Preserve full metadata in JSONL.
    with closing(sqlite3.connect(folder / "corpus.sqlite3")) as db, db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE units(unit_id TEXT PRIMARY KEY, doc_version_id TEXT, source_id TEXT,
                title TEXT, section TEXT, catalog_status TEXT, catalog_code TEXT, label TEXT,
                heading_path TEXT, body_text TEXT, body_sha256 TEXT, review_status TEXT,
                page_start INTEGER, page_end INTEGER, path TEXT, url TEXT, publication_url TEXT,
                file_sha256 TEXT, member TEXT, flags TEXT, source_unit_ids TEXT, source_body_sha256 TEXT,
                candidate_id TEXT UNIQUE, raw_start INTEGER, raw_end INTEGER, raw_slice_sha256 TEXT);
            CREATE INDEX lookup ON units(source_id, label);
            CREATE VIEW evidence AS SELECT *, 'article' AS kind FROM units;
            CREATE TABLE chunks(chunk_id TEXT PRIMARY KEY, parent_id TEXT REFERENCES units(unit_id),
                context_end INTEGER, evidence_start INTEGER, evidence_end INTEGER, search_text TEXT);
            CREATE INDEX parent ON chunks(parent_id);
        """)
        names = [c[1] for c in db.execute("PRAGMA table_info(units)")]
        placeholders = ",".join("?" for _ in names)
        db.executemany(f"INSERT INTO units VALUES ({placeholders})",
                       ([encode(r[k]) if isinstance(r.get(k), list) else r.get(k) for k in names] for r in rows))
        db.executemany("INSERT INTO chunks VALUES (?,?,?,?,?,?)",
                       ((f"{r['unit_id']}:C{i:04d}", r["unit_id"], c["context_end"], c["evidence_start"],
                         c["evidence_end"], c["search_text"]) for r in rows for i, c in enumerate(r["chunks"], 1)))


def verify(folder):
    with (OLD / "暂缓抽取.csv").open(encoding="utf-8-sig") as f:
        excluded = {x["单元ID"] for x in csv.DictReader(f)}
    assert len(excluded) == 35
    prior = {r["unit_id"]: digest(encode(r)) for r in read(OLD / "合并试抽取.jsonl")}
    keys, docs, sources, sections = set(), set(), set(), Counter()
    new, changed, count = set(), set(), 0
    with closing(sqlite3.connect((folder / "corpus.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        sql = db.execute("SELECT unit_id,body_text,body_sha256,label,candidate_id FROM units ORDER BY rowid")
        parts = db.execute("SELECT parent_id,context_end,evidence_start,evidence_end,search_text FROM chunks ORDER BY rowid")
        for r, stored in zip(read(folder / "条文集.jsonl"), sql, strict=True):
            u, t = r["unit_id"], r["body_text"]
            assert stored == (u, t, digest(t), r["label"], r.get("candidate_id"))
            assert r["body_sha256"] == digest(t) and r["review_status"] == "pending"
            assert u not in excluded and excluded.isdisjoint(r["source_unit_ids"] + r["alternate_ids"])
            key = r["source_id"], tag(r["label"])
            assert key not in keys, key
            keys.add(key)
            docs.add(r["doc_version_id"])
            sources.add(r["source_id"])
            sections[r["section"]] += 1
            if "candidate_id" in r:
                new.add(u)
            elif prior.pop(u) != digest(encode(r)):
                changed.add(u)
            stop = 0
            for c in r["chunks"]:
                h, a, b = c["context_end"], c["evidence_start"], c["evidence_end"]
                assert 0 <= h <= a < b <= len(t) and stop <= a and not t[max(h, stop):a].strip(), u
                assert c["search_text"] == (t[:h] + "\n" if h else "") + t[a:b], u
                assert next(parts) == (u, h, a, b, c["search_text"])
                stop = b
                count += 1
            assert stop and not t[stop:].strip(), u
        assert next(parts, None) is None
    assert not prior and changed == {uid(PDF, 14)}, changed
    assert new == {uid(v, seq) for v, _, seq, *_ in SPLITS} and len(keys) == 18222
    return dict(条文数=len(keys), 发布记录=len(sources), 文件版本=len(docs), 栏目=dict(sections),
                片段数=count, 新增=len(new), 旧条文更正=len(changed), 排除行数=len(excluded),
                JSONL_SHA256=sha(folder / "条文集.jsonl"))


def main():
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    with closing(sqlite3.connect((BASE / "corpus.sqlite3").as_uri() + "?mode=ro", uri=True)) as raw:
        raw.row_factory = sqlite3.Row
        rows, added, corrections = prepare(raw)
    with TemporaryDirectory(dir=OUT.parent) as tmp:
        stage = Path(tmp).resolve()
        publish(stage, rows, added, corrections)
        stats = verify(stage)
        (stage / "验收报告.json").write_bytes((json.dumps(stats, ensure_ascii=False, indent=2) + "\n").encode())
        if OUT.exists():
            for f in stage.iterdir():
                if not (OUT / f.name).is_file() or sha(f) != sha(OUT / f.name):
                    raise ValueError(f"Existing release differs: {f.name}")
        else:
            stage.rename(OUT)
        print(encode(stats))


if __name__ == "__main__":
    main()
