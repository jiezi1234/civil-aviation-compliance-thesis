"""Clause-level Chinese BM25 over the same eligible IDs as the chunk vector index."""
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata

import caac_source_graph as sg

FORMAT = "fts5-han-2-3-v1"
WORDS = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")
SPACES = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")
FILLERS = re.compile(r"请问|请帮我|怎么(?:办|做|算)?|应该如何|如何|是否|哪些|什么|能否|多少|需要|有没有|哪一条|对应条文"
                     r"|发生|出现|遇到|(?<=[\u3400-\u9fff])在(?=[\u3400-\u9fff])")
MAX_TERMS = 96


def tokens(text, query=False):
    text = SPACES.sub("", unicodedata.normalize("NFKC", text).casefold())
    if query:
        text = FILLERS.sub(" ", text)
    for word in WORDS.findall(text):
        if word.isascii():
            yield word
        else:
            for n in (2, 3):
                for i in range(len(word)-n+1):
                    yield word[i:i+n]


def query_terms(text):
    # Keep both the beginning and end of long questions. No user-supplied FTS operators.
    distinct = list(dict.fromkeys(tokens(text, query=True)))
    if len(distinct) > MAX_TERMS:
        distinct = distinct[:MAX_TERMS//2] + distinct[-MAX_TERMS//2:]
    return distinct


def fields(corpus):
    for uid, row in sorted(corpus.rows.items()):
        yield (uid, *(" ".join(tokens(row[k])) for k in ("title", "label", "body_text")))


class Keywords:
    def __init__(self, corpus, path):
        self.corpus = corpus
        self.path = path

    def build(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.path.parent) as temp:
            path = Path(temp) / self.path.name
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE version(release TEXT, format TEXT)")
                db.execute("INSERT INTO version VALUES(?,?)", (self.corpus.release, FORMAT))
                db.execute("""CREATE VIRTUAL TABLE docs USING fts5(
                    uid UNINDEXED, title, article, body, tokenize='unicode61 remove_diacritics 0')""")
                db.executemany("INSERT INTO docs(uid,title,article,body) VALUES(?,?,?,?)", fields(self.corpus))
                db.execute("INSERT INTO docs(docs) VALUES('optimize')")
                db.execute("INSERT INTO docs(docs) VALUES('integrity-check')")
                self._check(db)
                for actual, expected in zip(db.execute("SELECT * FROM docs ORDER BY rowid"),
                                            fields(self.corpus), strict=True):
                    sg.ensure(tuple(actual) == expected, "Keyword text drift")
            os.replace(path, self.path)
        return sg.file_sha(self.path)

    def _check(self, db):
        version, = db.execute("SELECT release,format FROM version")
        sg.ensure(tuple(version) == (self.corpus.release, FORMAT), "Wrong keyword index release")
        uids = [uid for uid, in db.execute("SELECT uid FROM docs")]
        sg.ensure(len(uids) == len(self.corpus.rows) and set(uids) == self.corpus.rows.keys(),
                  "Incomplete keyword index")

    def verify(self, expected):
        sg.ensure(sg.file_sha(self.path) == expected, "Keyword index checksum mismatch")
        with closing(sg.readonly(self.path)) as db:
            self._check(db)

    def search(self, query, *, allowed=None, limit=50):
        terms = query_terms(query)
        if not terms or (allowed is not None and not allowed):
            return []
        expression = " OR ".join(f'"{token}"' for token in terms)
        sql = "SELECT uid, bm25(docs,0,1.3,1,1) AS cost FROM docs WHERE docs MATCH ?"
        params = [expression]
        if allowed is not None:
            sql += " AND uid IN (SELECT value FROM json_each(?))"
            params.append(sg.pack(sorted(allowed)))
        sql += " ORDER BY cost,uid LIMIT ?"
        with closing(sg.readonly(self.path)) as db:
            hits = []
            for uid, cost in db.execute(sql, [*params, limit*3]):
                row = self.corpus.rows[uid]
                text = unicodedata.normalize("NFKC", row["title"] + " " + row["label"] + " " + row["body_text"])
                text = SPACES.sub("", text.casefold())
                # A lone generic bigram in a longer question (e.g. “制作”) is not a match.
                if allowed is None and len(terms) >= 4 and sum(t in text for t in terms) < 2:
                    continue
                hits.append(dict(unit_id=uid, score=-cost))
                if len(hits) >= limit:
                    break
            return hits
