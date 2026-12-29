"""Versioned Chroma index shared by the vector and graph runs."""
import json
import os

from caac_source_graph import ensure, digest, pack
from .corpus import WORK, MODEL, WIDTH
from .provider import check_vectors


class Index:
    def __init__(self, corpus, root=WORK):
        import chromadb
        from chromadb.config import Settings
        self.corpus = corpus
        self.meta = dict(authority="development", release_id=corpus.release, model=MODEL, width=WIDTH)
        self.name = "caac-qa-dev-" + corpus.release[:24]
        directory = str(root/"chroma")
        if os.name == "nt" and not directory.isascii():
            # Windows HNSW may write SQLite but lose the native segment files when
            # given an absolute path containing non-ASCII project directory names.
            directory = os.path.relpath(directory)
            ensure(directory.isascii(), "Run from the project root so Chroma can persist its index")
        self.client = chromadb.PersistentClient(path=directory,
                          settings=Settings(anonymized_telemetry=False, allow_reset=False))
        self.receipt = root / (self.name+".json")
        self.collection = None

    def _meta(self, key):
        p = self.corpus.pieces[key]
        return dict(self.meta, **{k:v for k,v in p.items() if k!="text"})

    def verify(self, collection):
        ensure(collection.metadata == self.meta, "Wrong index version")
        data = collection.get(include=["documents","metadatas","embeddings"])
        ensure(len(data["ids"])==len(self.corpus.pieces) and set(data["ids"])==self.corpus.pieces.keys(),
               "Index inventory mismatch")
        result = {}
        for key,doc,meta,vec in zip(data["ids"],data["documents"],data["metadatas"],
                                    data["embeddings"],strict=True):
            ensure(self._meta(key)==meta and doc==self.corpus.pieces[key]["text"],"Index drift")
            result[key] = vec.tolist()
        check_vectors(list(result.values()),len(result))
        return dict(self.meta, count=len(result), vector_sha256=digest(pack(result)))

    def build(self, models):
        if self.receipt.exists():
            return self.open()
        pieces = self.corpus.pieces
        ids = sorted(pieces)
        batches = []
        for offset in range(0,len(ids),10):
            keys = ids[offset:offset+10]
            batches.extend(models.embed([pieces[key]["text"] for key in keys]))
        c = self.client.get_or_create_collection(name=self.name,metadata=self.meta,
                  embedding_function=None,configuration={"hnsw":{"space":"cosine"}})
        ensure(c.metadata==self.meta and set(c.get(include=[])["ids"]).issubset(ids),
               "Unexpected existing collection")
        c.upsert(ids=ids, embeddings=batches, metadatas=[self._meta(k) for k in ids],
                 documents=[pieces[k]["text"] for k in ids])
        receipt = self.verify(c)
        tmp = self.receipt.with_suffix(".tmp")
        tmp.write_text(pack(receipt),encoding="utf-8")
        os.replace(tmp,self.receipt)
        self.collection = c
        return receipt

    def open(self):
        ensure(self.receipt.is_file(), "Build the pilot index first")
        c = self.client.get_collection(name=self.name,embedding_function=None)
        receipt = self.verify(c)
        ensure(receipt==json.loads(self.receipt.read_bytes()),"Index contents changed")
        self.collection = c
        return receipt

    def search(self, vector):
        check_vectors([vector], 1)
        found = self.collection.query(query_embeddings=[vector],n_results=20,
                                      include=["distances","metadatas","documents"])
        best = {}
        for key,d,meta,text in zip(*(found[k][0] for k in ("ids","distances","metadatas","documents")),
                                   strict=True):
            ensure(meta==self._meta(key) and text==self.corpus.pieces[key]["text"], "Hit not verified")
            uid = meta["unit_id"]
            row = dict(unit_id=uid,chunk_id=key,score=round(1-d,7))
            if uid not in best or best[uid]["score"]<row["score"]:
                best[uid]=row
        return sorted(best.values(),key=lambda r:(-r["score"],r["unit_id"]))
