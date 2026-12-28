"""Read the entire projection from Neo4j and count simple evidence paths; no model calls."""
from collections import Counter, defaultdict

import caac_source_graph as sg
from .cross_index import KINDS, allows_next
from .cross_store import GraphReader


def inventory(catalog,settings):
    """Re-read the same adjacency batches the service uses, then enumerate explicit references."""
    reader = GraphReader(catalog,settings)
    all_edges, seen = defaultdict(list), set()
    ids = sorted(catalog.outgoing)
    checks, batches = 0,0
    with reader.open(60) as read:
        for offset in range(0,len(ids),32):
            batches += 1
            for edge in read(ids[offset:offset+32],KINDS):
                sg.ensure(edge.key not in seen,"Duplicate link in graph read")
                seen.add(edge.key)
                for p in edge.evidence:
                    sg.span(catalog.rows[p["unit_id"]]["body_text"],*p["span"])
                    checks += 1
                if edge.kind=="REFERS_TO":
                    all_edges[edge.src].append(edge)
    sg.ensure(seen==set(catalog.links),"Graph read inventory incomplete")
    totals,starts,pairs = [Counter() for _ in range(3)],[set() for _ in range(3)],[set() for _ in range(3)]

    def visit(path,nodes,across):
        depth = len(path)
        info = totals[depth]
        for edge in all_edges.get(nodes[-1],()):
            if edge.dst in nodes:
                info["cycle_stops"] += 1
                continue
            if path and not allows_next(path[-1],catalog.rows[edge.src],edge.evidence[0]["span"][0]):
                info["scope_stops"] += 1
                continue
            changed = across or edge.rule=="named"
            info["paths"] += 1
            info["cross_carrier_paths"] += int(changed)
            starts[depth].add(nodes[0])
            pairs[depth].add((nodes[0],edge.dst))
            if depth<2:
                visit(path+[edge],nodes+[edge.dst],changed)

    for origin in all_edges:
        visit([],[origin],False)
    report = [dict(hops=i+1,unique_starts=len(starts[i]),unique_pairs=len(pairs[i]),
                   **{k:c[k] for k in ("paths","cross_carrier_paths","cycle_stops","scope_stops")})
              for i,c in enumerate(totals)]
    return dict(graph_batches=batches,links_read=len(seen),proofs_checked=checks,
                max_outgoing=max(map(len,catalog.outgoing.values()),default=0),
                explicit_only=report)
