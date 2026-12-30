"""One validated development snapshot for Chroma, FTS5 and rank fusion."""
from collections import defaultdict
from contextlib import closing
import hashlib
import json
import sqlite3

import caac_source_graph as sg
from .corpus import WIDTH
from .development import RETRIEVAL_ROOT
from .keywords import Keywords, query_terms
from .provider import check_vectors
from .retrieval import Index
from .vector_cache import VectorCache, vector_key

BATCH_SIZE = 384
POOL = 50
RRF_K = 20


class RetrievalOffline(Exception):
    """A read failed operationally. Never use this for a source mismatch."""


def fuse(vector_hits, keyword_hits, limit=20):
    """Fuse ordinal ranks, never compare a BM25 score directly to cosine similarity."""
    combined = {}
    for channel, hits in (("vector", vector_hits), ("keyword", keyword_hits)):
        for rank, hit in enumerate(hits, 1):
            uid = hit["unit_id"]
            item = combined.setdefault(uid, dict(unit_id=uid, score=0.0, chunk_id=None))
            if channel in item:
                continue
            item[channel] = rank
            if hit.get("chunk_id"):
                item["chunk_id"] = hit["chunk_id"]
            item["score"] += (RRF_K + 1) / (RRF_K + rank)
    return sorted(combined.values(), key=lambda h: (-h["score"], h["unit_id"]))[:limit]


class DevelopmentIndex(Index):
    def __init__(self, corpus, root=RETRIEVAL_ROOT):
        path = root / corpus.release
        super().__init__(corpus, path)
        self.cache_path = root / "vectors.sqlite3"
        self.keywords = Keywords(corpus, path / "keywords.sqlite3")
        self.chunks = defaultdict(list)
        for key, piece in corpus.pieces.items():
            self.chunks[piece["unit_id"]].append(key)

    def _groups(self):
        keys = sorted(self.corpus.pieces)
        for i in range(0, len(keys), BATCH_SIZE):
            yield keys[i:i+BATCH_SIZE]

    def _verify_vectors(self, collection, expected=None):
        import numpy as np
        sg.ensure(collection.metadata == self.meta and collection.count() == len(self.corpus.pieces),
                  "Incomplete or wrong development index")
        digest = hashlib.sha256()
        for keys in self._groups():
            data = collection.get(ids=keys, include=["metadatas", "documents", "embeddings"])
            sg.ensure(len(data["ids"]) == len(keys) and set(data["ids"]) == set(keys), "Missing vectors")
            vectors = np.asarray(data["embeddings"], dtype="<f4")
            sg.ensure(vectors.shape == (len(keys), WIDTH) and np.isfinite(vectors).all()
                      and np.any(vectors, axis=1).all(), "Invalid stored vectors")
            group = {}
            for key, doc, meta, vector in zip(data["ids"], data["documents"], data["metadatas"],
                                              vectors, strict=True):
                sg.ensure(doc == self.corpus.pieces[key]["text"] and meta == self._meta(key), "Vector source drift")
                blob = vector.tobytes()
                if expected is not None:
                    # Chroma's cosine collection can normalize a float32 vector on ingestion.
                    # Compare against the checked input, then fingerprint the actual stored bytes.
                    original = np.frombuffer(expected.blob(doc), dtype="<f4")
                    sg.ensure(np.max(np.abs(vector - original)) < 1e-6, "Embedding assigned to wrong source")
                group[key] = blob
            for key in keys:
                digest.update(key.encode())
                digest.update(group[key])
        return digest.hexdigest()

    def build(self):
        if self.receipt.exists():
            return self.open()
        with closing(sg.readonly(self.cache_path)) as db:
            cache = VectorCache(db, initialize=False)
            expected = cache.keys()
            sg.ensure(all(vector_key(p["text"]) in expected for p in self.corpus.pieces.values()),
                      "Embedding stage not complete")
            collection = self.client.get_or_create_collection(
                name=self.name, metadata=self.meta, embedding_function=None,
                configuration={"hnsw":{"space":"cosine", "num_threads":1, "ef_search":160}})
            sg.ensure(collection.metadata == self.meta, "Wrong collection")
            done = set(collection.get(include=[])["ids"])
            sg.ensure(done <= self.corpus.pieces.keys(), "Unknown persisted chunks")
            for keys in self._groups():
                ids = [k for k in keys if k not in done]
                if ids:
                    docs = [self.corpus.pieces[k]["text"] for k in ids]
                    collection.add(ids=ids, embeddings=[cache.read(t) for t in docs],
                                   metadatas=[self._meta(k) for k in ids], documents=docs)
            vectors = self._verify_vectors(collection, cache)
        keywords = self.keywords.build()
        receipt = dict(self.meta, clauses=len(self.corpus.rows), count=collection.count(),
                       vector_sha256=vectors, keyword_sha256=keywords)
        sg.save(self.receipt, receipt)
        self.collection = collection
        return receipt

    def open(self):
        sg.ensure(self.receipt.is_file(), "Build the development index first")
        receipt = json.loads(self.receipt.read_bytes())
        self.keywords.verify(receipt["keyword_sha256"])
        collection = self.client.get_collection(name=self.name, embedding_function=None)
        actual = dict(self.meta, clauses=len(self.corpus.rows), count=collection.count(),
                      vector_sha256=self._verify_vectors(collection), keyword_sha256=receipt["keyword_sha256"])
        sg.ensure(receipt == actual, "Development index checksum mismatch")
        self.collection = collection
        return receipt

    def search(self, vector, *, allowed=None, limit=POOL):
        check_vectors([vector], 1)
        if allowed is not None and not allowed:
            return []
        where = {"unit_id":{"$in":sorted(allowed)}} if allowed is not None else None
        try:
            found = self.collection.query(query_embeddings=[vector], n_results=min(limit*2,len(self.corpus.pieces)),
                                          where=where, include=["distances","metadatas","documents"])
        except (sg.Invalid,KeyError,ValueError):
            raise
        except Exception:
            # Keep the native driver boundary narrow. Never hide validation below.
            raise RetrievalOffline from None
        best = {}
        for key, distance, meta, doc in zip(*(found[k][0] for k in
                ("ids","distances","metadatas","documents")), strict=True):
            sg.ensure(meta == self._meta(key) and doc == self.corpus.pieces[key]["text"], "Vector hit drift")
            uid = meta["unit_id"]
            sg.ensure(allowed is None or uid in allowed, "Out-of-scope hit")
            hit = dict(unit_id=uid, chunk_id=key, score=round(1-distance, 7))
            if uid not in best or hit["score"] > best[uid]["score"]:
                best[uid] = hit
        return sorted(best.values(), key=lambda h: (-h["score"], h["unit_id"]))[:limit]

    def retrieve(self, query, vector, *, allowed=None, hybrid=True, limit=20):
        lexical, vectors, trace = [], [], {}
        if hybrid:
            try:
                lexical = self.keywords.search(query,allowed=allowed,limit=POOL)
            except (sqlite3.OperationalError,OSError,RuntimeError):
                if vector is None:
                    raise RetrievalOffline from None
                trace["degraded"] = "keyword_unavailable"
        if vector is not None:
            try:
                vectors = self.search(vector,allowed=allowed)
            except (RetrievalOffline,OSError,RuntimeError):
                if not hybrid or trace:
                    raise RetrievalOffline from None
                trace["degraded"] = "vector_unavailable"
        hits = fuse(vectors, lexical, limit) if hybrid else vectors[:limit]
        terms = query_terms(query)
        for hit in hits:
            uid = hit["unit_id"]
            sg.ensure(uid in self.corpus.rows and (allowed is None or uid in allowed), "Unknown keyword hit")
            if not hit.get("chunk_id"):
                def relevance(key):
                    piece = self.corpus.pieces[key]
                    text = self.corpus.rows[uid]["body_text"][piece["start"]:piece["end"]]
                    return sum(len(t) for t in terms if t in text)
                hit["chunk_id"] = max(self.chunks[uid], key=relevance)
        return hits, dict(**trace,vector_count=len(vectors), keyword_count=len(lexical),
                          overlap=len({h["unit_id"] for h in vectors} & {h["unit_id"] for h in lexical}))
