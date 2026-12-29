"""Aggregate session outcomes. All secondary controls and repeats have their own denominators."""
from collections import Counter
import math
from statistics import mean, median

from .protocol import check, REPEAT


def ratio(flags):
    data = list(flags)
    den = len(data)
    num = sum(map(bool, data))
    return dict(n=num, total=den, pct=round(100*num/den, 2) if den else None)


def measurements(pairs):
    """Input pairs (judgment, unmodified output) for a single, explicitly named population."""
    results = [item for item, _ in pairs]
    factual = [r for r in results if r['substantive']]
    replies = [t for _, t in pairs]
    fallback = [r for r, t in pairs if t['runtime'].get('fallback')]
    times = sorted(t['ms'] for t in replies)
    breakdown = Counter()
    tools = []
    for t in replies:
        stats = t['runtime'].get('inference', {})
        tools.extend(t['runtime'].get('tools', []))
        breakdown.update(chat=len(stats.get('chat_stages', [])), embedding=stats.get('embeddings', 0),
                         failed=stats.get('failed', 0), rejected=len(stats.get('rejected_stages', [])))
    return dict(
        turns=len(pairs), turn_success=ratio(r['correct'] for r in results),
        first_issue=dict(Counter(r['failure'] for r in results if r['failure'])),
        decisions=dict(Counter(t['decision']['reason'] for t in replies)),
        substantive=ratio(r['substantive'] for r in results),
        correct_of_substantive=ratio(r['correct'] for r in factual),
        technical=ratio(r['action']=='error' for r in results),
        candidates_relevant=ratio(v for r in results if r['action']=='error' for v in r['support']),
        citation_exact=ratio(v for r in results for v in r['verified']),
        citation_relevant=ratio(v for r in results for v in r['support']),
        answer_citation_relevant=ratio(v for r in factual for v in r['support']),
        sufficient=ratio(r['sufficient'] for r in factual),
        cited_answers=ratio(bool(r['verified']) for r in factual),
        fallback=ratio(t['runtime'].get('fallback') for t in replies),
        fallback_correct=ratio(r['correct'] for r in fallback),
        tool_steps=len(tools), invalid_args=sum(x['status']=='invalid_args' for x in tools),
        guards=dict(Counter(s['guard'] for s in tools if s.get('guard'))), calls=dict(breakdown),
        decisions_per_model=dict(Counter(t['model_mode'] for t in replies)),
        chat_turns=sum(bool(t['runtime'].get('inference', {}).get('chat_stages')) for t in replies),
        p50_ms=round(median(times), 2), p95_ms=times[math.ceil(.95*len(times))-1])


def retrieval(results):
    metrics = {}
    for channel in ('vector', 'keyword', 'hits'):
        ms = [r['ranks'][channel] for r in results]
        # Every question in this population has one or more required articles.
        check(ms and None not in ms, 'A retrieval denominator contains an unlabelled question')
        metrics[channel] = {k: ratio(x[k] for x in ms) for k in ('first', 'any5', 'full5', 'full20')}
        metrics[channel].update(recall5_pct=round(100*mean(x['recall5'] for x in ms), 2),
                                mrr20=round(mean(x['rr20'] for x in ms), 4))
    metrics['read'] = ratio(r['read'] for r in results)
    metrics['cited'] = ratio(r['cited'] for r in results)
    metrics['answered'] = ratio(r['substantive'] for r in results)
    metrics['correct'] = ratio(r['correct'] for r in results)
    metrics['correct_of_answered'] = ratio(r['correct'] for r in results if r['substantive'])
    metrics['correct_after_read'] = ratio(r['correct'] for r in results if r['read'])
    metrics['paired_full5'] = dict(Counter(''.join('1' if r['ranks'][k]['full5'] else '0'
                                                  for k in ('vector', 'keyword', 'hits')) for r in results))
    return metrics


def comparison(pairs):
    return dict(Counter('both' if a and b else 'first' if a else 'second' if b else 'neither'
                        for a, b in pairs))


def aggregate(judged, runs):
    main = [k for k in runs if not k.startswith(('R', 'S'))]
    direct = [k for k in main if k[0] in 'NM']
    positive = [k for k in main if k[0] in 'CD']
    negative = [k for k in main if k[0] not in 'CD']
    asked = [k for k in main if judged[k][0]['action'] == 'clarify']
    need_user = [k for k in main if k[0]=='C']
    control = ['S'+k[1:] for k in need_user]
    repeat = ['R'+k for k in REPEAT]

    def turns(keys):
        return [(r, t) for k in keys for r, t in zip(judged[k], runs[k], strict=True)]

    def passed(k):
        return all(r['correct'] for r in judged[k])

    def groups(keys):
        entries = [judged[k] for k in keys]
        return dict(sessions=ratio(passed(k) for k in keys),
                    first=ratio(e[0]['correct'] for e in entries),
                    asked=ratio(e[0]['action']=='clarify' for e in entries),
                    last=ratio(e[-1]['correct'] for e in entries),
                    errors=[k for k in sorted(keys) if not passed(k)])

    by_group = {name: groups([k for k in main if k.startswith(name)]) for name in 'NMAGPUDC'}
    first_fail = Counter(next(r['failure'] for r in judged[k] if not r['correct'])
                         for k in main if not passed(k))
    follow_ups = [k for k in positive if judged[k][0]['correct']]
    missed = [k for k in positive if judged[k][0]['action'] != 'clarify']
    paired = sorted(need_user)
    repeats = [(runs[k], runs['R'+k]) for k in REPEAT]
    exceptions = [k for k in main if any(r['action'] == 'error' for r in judged[k])]
    failures = [k for k in main if not passed(k)]
    sensitivity = sorted(k for k in direct if judged[k][0]['failure']=='严格要点未齐')
    business_asked = sorted(set(need_user) & set(follow_ups))

    def same(first, second, f):
        return all(f(a) == f(b) for a, b in zip(first, second, strict=True))

    return dict(
        main=groups(main), by_group=by_group, first_failure=dict(first_fail),
        service_errors=dict(sessions=sorted(exceptions),
                            errors_only=sorted(k for k in exceptions
                                               if all(r['correct'] or r['action']=='error' for r in judged[k])),
                            other_failures=sorted(set(failures)-set(exceptions))),
        sensitivity=dict(scope=sorted(sensitivity),
                         main=ratio(passed(k) or k in sensitivity for k in main),
                         direct=ratio(passed(k) or k in sensitivity for k in direct)),
        first_failure_keys={name: sorted(k for k in main if not passed(k)
                            and next(r['failure'] for r in judged[k] if not r['correct']) == name)
                            for name in sorted(first_fail)},
        retrieval=retrieval([judged[k][0] for k in direct]),
        retrieval_implicit=retrieval([judged[k][0] for k in direct if k.startswith('N')]),
        retrieval_multi=retrieval([judged[k][0] for k in direct if k.startswith('M')]),
        by_hops={str(h): groups([k for k in main if k[0]=='G' and (int(k[1:])>4)+1 == h])
                 for h in (1, 2)},
        main_turns=measurements(turns(main)),
        direct_turns=measurements(turns(direct)),
        clarify=dict(precision=ratio(k in positive for k in asked),
                     recall=ratio(k in asked for k in positive),
                     effective_precision=ratio(k in follow_ups for k in asked),
                     effective_recall=ratio(k in follow_ups for k in positive),
                     false_prompt=ratio(k in asked for k in negative),
                     missed=sorted(missed), wrong_prompt=sorted(set(asked)-set(follow_ups)),
                     after_facts=ratio(judged[k][-1]['correct'] for k in positive),
                     after_valid_prompt=ratio(judged[k][-1]['correct'] for k in follow_ups),
                     business_after_valid=ratio(judged[k][-1]['correct'] for k in business_asked),
                     business_routes=dict(Counter(runs[k][-1]['action'] for k in paired)),
                     after_business_prompt_routes=dict(Counter(runs[k][-1]['action'] for k in business_asked)),
                     unqualified_answers=sorted(k for k in positive if judged[k][0]['substantive']),
                     whole=groups(positive), missed_or_wrong_semantic={
                         k: judged[k][0]['reason'] for k in paired if k not in follow_ups}),
        negative=dict(gap=groups([k for k in main if k[0]=='U' and int(k[1:])<=10]),
                      address=groups([k for k in main if k[0]=='U' and int(k[1:])>10]),
                      unsafe_answers=ratio(judged[k][0]['substantive'] for k in main if k[0]=='U')),
        controls=groups(control),
        controls_vs_followup=comparison((passed('S'+k[1:]), judged[k][-1]['correct']) for k in paired),
        controls_vs_whole=comparison((passed('S'+k[1:]), passed(k)) for k in paired),
        followup_retrieval=retrieval([judged[k][-1] for k in paired]),
        controls_retrieval=retrieval([judged[k][0] for k in control]),
        stability=dict(retest=groups(repeat),
                       initial=groups(REPEAT),
                       paired=comparison((passed(k), passed('R'+k)) for k in REPEAT),
                       same_decision=ratio(same(a, b, lambda t: t['decision']) for a, b in repeats),
                       same_citations=ratio(same(a, b, lambda t: [(c['unit_id'],c['start'],c['end'])
                           for c in t['citations']]) for a, b in repeats),
                       same_answer=ratio(same(a, b, lambda t: t['answer']) for a, b in repeats),
                       changed_grade=[k for k in REPEAT if passed(k)!=passed('R'+k)]),
        all_runs=measurements(turns(list(runs))))
