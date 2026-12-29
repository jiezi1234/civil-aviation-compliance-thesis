"""Resumable, content-addressed cache for public source pieces only, never user queries."""
from contextlib import closing
import hashlib
import sqlite3
import struct
from time import monotonic, sleep

import caac_source_graph as sg
from .corpus import MODEL, WIDTH
from .provider import Models, ProviderError, check_vectors

FORMAT = struct.Struct(f"<{WIDTH}f")
BATCH = 10


def vector_key(text):
    return sg.digest(sg.pack([MODEL, WIDTH, text]))


def checksum(key, blob):
    return hashlib.sha256(key.encode("ascii") + blob).hexdigest()


class VectorCache:
    def __init__(self, db, *, initialize=True):
        self.db = db
        if not initialize:
            return
        db.execute("CREATE TABLE IF NOT EXISTS vectors("
                   "key TEXT PRIMARY KEY, vector BLOB NOT NULL, sha TEXT NOT NULL) WITHOUT ROWID")
        db.execute("CREATE TABLE IF NOT EXISTS batches("
                   "id INTEGER PRIMARY KEY, source TEXT, size INTEGER, tokens INTEGER)")

    def keys(self):
        return {k for k, in self.db.execute("SELECT key FROM vectors")}

    def stats(self):
        return {source: dict(batches=n, texts=size, tokens=tokens) for source, n, size, tokens in
                self.db.execute("SELECT source,count(*),sum(size),sum(tokens) FROM batches GROUP BY source")}

    def read(self, text):
        vector = list(FORMAT.unpack(self.blob(text)))
        check_vectors([vector], 1)
        return vector

    def blob(self, text):
        key = vector_key(text)
        item = self.db.execute("SELECT vector,sha FROM vectors WHERE key=?", (key,)).fetchone()
        sg.ensure(item and len(item[0]) == FORMAT.size and checksum(key, item[0]) == item[1],
                  "Missing or changed embedding")
        return item[0]

    def put(self, texts, vectors, source, tokens):
        check_vectors(vectors, len(texts))
        with self.db:
            for text, vector in zip(texts, vectors, strict=True):
                key, blob = vector_key(text), FORMAT.pack(*vector)
                self.db.execute("INSERT INTO vectors VALUES (?,?,?)", (key, blob, checksum(key, blob)))
            self.db.execute("INSERT INTO batches(source,size,tokens) VALUES(?,?,?)",
                            (source, len(texts), tokens))

    def seed_pilot(self, pilot):
        """Reuse only validated public batches with the exact original model, width and texts."""
        saved = Models({}, cache=True)
        seen = self.keys()
        ids = sorted(pilot.pieces)
        try:
            for i in range(0, len(ids), BATCH):
                batch = [pilot.pieces[k]["text"] for k in ids[i:i+BATCH]]
                if all(vector_key(t) in seen for t in batch):
                    continue
                try:
                    vectors = saved.embed(batch)
                except ProviderError as exc:
                    if str(exc) != "cache_miss":
                        raise
                    continue
                new = {}
                for t, v in zip(batch, vectors, strict=True):
                    if vector_key(t) not in seen:
                        new[t] = v
                        seen.add(vector_key(t))
                if new:
                    self.put(list(new), list(new.values()), "pilot", 0)
        finally:
            saved.close()


def inventory(corpus):
    return list(dict.fromkeys(corpus.pieces[k]["text"] for k in sorted(corpus.pieces)))


def prepare(corpus, root, models=None, report=print):
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root/"vectors.sqlite3")) as db:
        cache = VectorCache(db)
        cache.seed_pilot(corpus.pilot)
        seen = cache.keys()
        docs = inventory(corpus)
        todo = [text for text in docs if vector_key(text) not in seen]
        info = dict(release=corpus.release, clauses=len(corpus.rows), pieces=len(corpus.pieces),
                    distinct=len(docs), cached=len(docs)-len(todo), pending=len(todo),
                    pending_chars=sum(map(len, todo)), batches=(len(todo)+BATCH-1)//BATCH,
                    usage=cache.stats())
        report(sg.pack(info))
        if models is None:
            return info
        # A durable transaction after every batch bounds recovery work to a single batch.
        started = monotonic()
        for i in range(0, len(todo), BATCH):
            batch = todo[i:i+BATCH]
            for attempt in range(5):
                begin = monotonic()
                try:
                    vectors = models.embed(batch)
                    break
                except ProviderError as exc:
                    if attempt == 4 or not str(exc).endswith(
                            ("_429", "_408", "_500", "_502", "_503", "_504", "TimeoutError", "ConnectionError")):
                        raise
                    report(sg.pack(dict(retry=attempt+1, error=str(exc), cursor=i)))
                    sleep(2**(attempt+1))
            tokens = (models.calls[-1]["usage"] or {}).get("total_tokens", 0)
            cache.put(batch, vectors, "provider", tokens)
            count = i+len(batch)
            if i % 500 == 0 or count == len(todo):
                report(sg.pack(dict(completed=count, target=len(todo), elapsed=round(monotonic()-started, 1),
                                    usage=cache.stats())))
            sleep(max(0, 0.2 - (monotonic()-begin)))
        return dict(pending=0, usage=cache.stats())
