"""Read both graph projections and verify every old reference was retained at its original location."""
import argparse
from collections import defaultdict
import json

from dotenv import dotenv_values
from neo4j import READ_ACCESS

import caac_neo4j_import as neo
from qa_eval.protocol import CROSS, ROOT, check, fingerprint, load, pack, save_new
from qa_eval.link_regression import RELEASE, REPORT

READ = """
MATCH (s:Clause)-[r]->(t:Clause)
WHERE r.caac_import=$tag
RETURN s.unit_id AS src, t.unit_id AS dst, r.caac_key AS uid, type(r) AS kind,
       r.release_id AS release, r.published AS published, r.evidence_json AS evidence,
       r.qualifier AS qualifier
ORDER BY uid
"""


def snapshot(tx,tag,release):
    edges = []
    for e in tx.run(READ,tag=tag):
        check(e['release']==release and e['published'] is False,'Unexpected release')
        evidence = json.loads(e['evidence'])
        origin,target = evidence[:2]
        check((origin['unit_id'],target['unit_id'])==(e['src'],e['dst']),'Changed endpoints')
        edges.append(dict(key=e['uid'],pair=(e['src'],e['dst'],e['kind']),src=origin['span'],
                          scoped=bool(e['qualifier']),bound=any(p['role']=='被引项' for p in evidence)))
    check(len(edges)==len({e['key'] for e in edges}),'Duplicated assertion')
    return edges


def compare():
    with neo.connect(dotenv_values(ROOT/'.env')) as driver, driver.session(
            database='neo4j',default_access_mode=READ_ACCESS) as session:
        with session.begin_transaction(timeout=60) as tx:
            before = snapshot(tx,'caac-clause-links-v1',CROSS)
            after = snapshot(tx,'caac-clause-links-v2',RELEASE)
    check((len(before),len(after))==(1110,3482),'Wrong release sizes')
    by_pair = defaultdict(list)
    for row in after:
        by_pair[row['pair']].append(row)
    replacements = []
    used = set()
    for old in before:
        a,b,quote = old['src']
        matches = []
        for candidate in by_pair[old['pair']]:
            lo,hi,raw = candidate['src']
            if lo<=a<b<=hi and raw[a-lo:b-lo]==quote:
                matches.append(candidate)
        check(len(matches)==1 and matches[0]['key'] not in used,'Missing or ambiguous retained reference')
        new = matches[0]
        used.add(new['key'])
        if old['src']!=new['src']:
            replacements.append(dict(pair=list(old['pair']),old=old['src'],new=new['src']))
    return dict(before=fingerprint(before), after=fingerprint(after), retained=len(used),
                added=len(after)-len(used), wider=len(replacements), widened_quotes=replacements,
                scoped=sum(r['scoped'] for r in after),bound=sum(r['bound'] for r in after))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',action='store_true')
    summary = compare()
    path = REPORT/'delta.json'
    if parser.parse_args().archive:
        save_new(path,summary)
    else:
        check(load(path)==summary,'Difference changed')
    print(pack({k:v for k,v in summary.items() if k!='widened_quotes'}))


if __name__=='__main__':
    main()
