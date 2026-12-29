"""After-the-fact offline probes of route decisions. No calls to an LLM, graph or embedding API."""
from contextlib import closing
from types import SimpleNamespace

import caac_source_graph as sg
from qa_dev import routing, cross_route, local_lookup, clarification
from qa_dev.cross_index import Catalog
from qa_dev.facts import Turn, extract
from .protocol import CROSS, check


def probe(cases, runs):
    catalog = Catalog.build()
    check(catalog.release == CROSS, 'Graph catalog changed')
    output = dict(followups={}, documents={}, addresses={}, graph={}, control_conflicts={})
    addresses = SimpleNamespace(titles={t for t, _ in catalog.titles}, addresses=catalog.titles)
    with closing(sg.readonly()) as db:
        for key, turns in sorted(runs.items()):
            if key[0] in 'RS':
                continue
            case = cases[key]
            msg = case['question']
            if key.startswith('C'):
                question = case['standalone']
                conditions = extract(Turn(message=question, revision=0))
                if conditions.conflicts:
                    output['control_conflicts']['S'+key[1:]] = sorted(conditions.conflicts)
                pending = turns[0].get('clarification')
                ctx = dict(root=msg, topic='query', facts={}, basis={}, refs=[], pending=[])
                if pending:
                    ctx['clarification'] = pending
                def route(reply):
                    return routing.decide(ctx, Turn(message=reply, revision=1)).kind
                info = dict(reply_route=turns[-1]['action'], prompt=pending is not None)
                if pending:
                    info['replayed'] = route(case['reply'])
                    info['options'] = [dict(choice=x, route=route(x)) for x in pending['options']]
                targets = {s['unit_id'] for s in [*case['sources'], case['alternative']]}
                lookup = turns[0]['retrieval']
                info['both_available5'] = targets.issubset(lookup.get('hits', [])[:5])
                info['both_read'] = targets.issubset(lookup.get('read', []))
                output['followups'][key] = info
            if key.startswith('D'):
                name = case['sources'][0]['title']
                pending = turns[0].get('clarification')
                if pending:
                    def resolve(reply):
                        parsed = clarification.resolve(pending, reply)
                        return dict(kind=parsed[0], value=parsed[1],
                                    exact=parsed[1] == f'《{name}》') if parsed else None
                    output['documents'][key] = dict(reply=resolve(case['reply']),
                                                    quoted=resolve(f'《{name}》'))
            if key.startswith('A'):
                alt = msg.replace('完整条文', '全文')
                output['addresses'][key] = dict(direct=local_lookup.original_request(msg, addresses),
                                              alternative=local_lookup.original_request(alt, addresses))
            if key.startswith('G'):
                match = cross_route.REVERSE.search(msg)
                diag = dict(reverse_match=match[0] if match else '', edges=[])
                for variant, q in [('actual', msg), ('neutral', msg.replace('哪条两跳引用链', '两跳引用链'))]:
                    try:
                        req = cross_route.parse(q)
                        diag[variant] = None if not req else dict(start=req.start, end=req.end, hops=req.hops)
                    except cross_route.InvalidRequest as error:
                        diag[variant] = dict(error=str(error))
                for l, r in zip(case['sources'], case['sources'][1:]):
                    a, b = l['unit_id'], r['unit_id']
                    outgoing = [catalog.links[k] for k in catalog.outgoing.get(a, [])]
                    linked = [e for e in outgoing if e.dst == b and e.kind == 'REFERS_TO']
                    pointers = db.execute('SELECT quote,reason FROM citation_hint '
                                          'WHERE origin=? AND target=?', (a,b)).fetchall()
                    diag['edges'].append(dict(start=l['label'], end=r['label'],
                                              hint=[dict(p) for p in pointers], linked=bool(linked),
                                              qualifiers=[p.qualifier for p in linked]))
                output['graph'][key] = diag
    return output
