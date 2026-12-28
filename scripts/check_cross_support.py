"""Test-only adjacency reader. Integration tests use the production Neo4j adapter."""
from contextlib import contextmanager

from qa_dev.cross_route import active_catalog
from qa_dev.cross_search import Explorer


class MemoryReader:
    def __init__(self,catalog):
        self.catalog = catalog
        self.calls = []
        self.failure = None

    @contextmanager
    def open(self,budget):
        def read(seeds,kinds):
            self.calls.append((set(seeds),list(kinds)))
            if self.failure:
                raise self.failure
            return [self.catalog.links[key] for uid in seeds for key in self.catalog.outgoing.get(uid,())
                    if self.catalog.links[key].kind in kinds]
        yield read


def development(catalog=None):
    catalog = catalog or active_catalog()
    return Explorer(catalog,{},reader=MemoryReader(catalog))
