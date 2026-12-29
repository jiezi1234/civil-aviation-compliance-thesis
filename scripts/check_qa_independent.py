"""Offline regression tests. Only the bundled archive and Python's standard library are required."""
import copy
import json
import tempfile
from pathlib import Path
import unittest

from qa_eval.judge import (assess, base_key, candidate_metrics, expected, inspect_turn,
                           path_ok, read_locked, verify_citation)
from qa_eval.metrics import ratio
from qa_eval.protocol import ARCHIVE, fingerprint, load, schedule
from qa_eval.replay import audited_rows, read_data, replay
from qa_eval.report import diagnostic, render


class IndependentStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.runs, _, _, cls.notes, cls.refs, cls.ids = read_data()
        cls.rows = load(ARCHIVE/'articles.json')
        cls.scores = load(ARCHIVE/'scores.json')
        cls.metrics = load(ARCHIVE/'metrics.json')
        cls.diagnostics = load(ARCHIVE/'diagnostics.json')

    def inspect(self, key, n=1, **changes):
        return inspect_turn(self.cases[base_key(key)], key, n,
                            self.runs[key][n-1] | changes, self.rows)

    def test_full_replay(self):
        self.assertEqual(replay(), self.metrics)

    def test_schedule_only_contains_questions(self):
        tasks = schedule(list(self.cases.values()))
        self.assertTrue(all(set(t) == {'key','messages'} for t in tasks))
        self.assertEqual(len(tasks), 150)
        self.assertEqual(len(set(t['key'] for t in tasks)), 150)
        self.assertEqual(sum(len(t['messages']) for t in tasks[:120]), 142)
        self.assertEqual([k['key'][0] for k in tasks[120:]], ['S']*14 + ['R']*16)
        self.assertEqual(expected('S03', 1), 'answer')
        self.assertEqual(expected('RC09', 1), 'clarify')
        self.assertEqual(expected('RC09', 2), 'answer')

    def test_no_unfinished_or_reordered_log(self):
        log = (ARCHIVE/'run.jsonl').read_bytes().splitlines(keepends=True)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'edited.jsonl'
            for bad in (log[:-1], [log[0],log[2],log[1],*log[3:]], [*log[:5],*log[6:]]):
                path.write_bytes(b''.join(bad))
                with self.assertRaises(ValueError):
                    read_locked(path)

    def test_missing_retrieval_counts_as_zero(self):
        r = candidate_metrics(['a','b'], [])
        self.assertFalse(r['any5'])
        self.assertEqual(r['rr20'], 0)
        self.assertEqual(r['recall5'], 0)
        self.assertIsNone(candidate_metrics([], ['a']))
        self.assertIsNone(ratio([])['pct'])

    def test_distinct_article_rank_and_two_targets(self):
        r = candidate_metrics(['a','b'], ['x','x','a','y','z','w','b'])
        self.assertEqual(r['ranks'], [2,6])
        self.assertTrue(r['any5'])
        self.assertFalse(r['full5'])
        self.assertTrue(r['full20'])
        self.assertEqual(r['recall5'], .5)
        self.assertEqual(r['rr20'], .5)
        self.assertEqual(candidate_metrics(['a'], list(range(20))+['a'])['rr20'], 0)

    def test_source_tampering(self):
        t = self.runs['N01'][0]
        c = t['citations'][0]
        src = self.rows[c['unit_id']]
        self.assertTrue(verify_citation(c, t, src))
        for key, val in dict(doc_version_id='x', body_sha256='x', file_sha256='x',
                             focus=c['focus']+'。', history_ok=False,
                             title='同名异版', label='相邻条', start=-1, end=c['end']-1).items():
            with self.subTest(key=key):
                self.assertFalse(verify_citation(c | {key: val}, t, src))
        self.assertFalse(verify_citation(c, t | dict(retrieval={}), src))
        self.assertFalse(verify_citation(c, t | dict(history_ok=False), src))
        self.assertFalse(verify_citation(c, t, src | dict(body_text=src['body_text']+'。')))
        with self.assertRaises(ValueError):
            audited_rows(self.rows | {c['unit_id']: src | dict(title='x')}, self.refs, self.ids)

    def test_wrong_evidence_and_unreviewed_changes(self):
        t = self.runs['N01'][0]
        review = self.notes['N01'][0]
        result = self.inspect('N01')
        self.assertTrue(assess(result, t, review)['correct'])
        self.assertFalse(assess(result, t, review | dict(sufficient=False))['correct'])
        rejected = assess(result, t, review | dict(supports=[False]*len(t['citations'])))
        self.assertFalse(rejected['correct'] or rejected['sufficient'])
        with self.assertRaises(ValueError):
            assess(result, t | dict(answer='未经核对的新答复'), review)
        with self.assertRaises(ValueError):
            assess(result, t, review | dict(supports=[]))

    def test_graph_must_prove_every_step(self):
        turn = self.runs['G06'][0]
        goal = [s['unit_id'] for s in self.cases['G06']['sources']]
        def complete(steps):
            return path_ok(steps, goal, self.rows, turn['citations'])
        path = turn['paths'][0]
        self.assertTrue(complete(path))
        self.assertFalse(complete(path[:1]))
        self.assertFalse(complete(path[::-1]))
        self.assertFalse(complete([path[0], path[1] | dict(relation='OTHER')]))
        altered = copy.deepcopy(path)
        altered[1]['spans'][0][3] += '。'
        self.assertFalse(complete(altered))

    def test_abstention_requires_scope_and_a_decision(self):
        self.assertTrue(self.inspect('U01')['automation'])
        self.assertFalse(self.inspect('U01', retrieval={})['automation'])
        self.assertTrue(self.inspect('U12')['automation'])
        self.assertFalse(self.inspect('U05')['automation'])
        self.assertEqual(self.scores['U05'][0]['failure'], '技术异常')
        self.assertFalse(self.scores['U01'][0]['sufficient'])
        self.assertFalse(self.inspect('P01', unanswered='')['automation'])
        self.assertFalse(self.inspect('P01', citations=[])['automation'])

    def test_clarification_alone_does_not_pass(self):
        self.assertTrue(self.scores['C01'][0]['correct'])
        self.assertFalse(self.scores['C01'][1]['correct'])
        self.assertIn('C01', self.metrics['main']['errors'])
        self.assertTrue(self.scores['D08'][1]['correct'])
        self.assertEqual(self.scores['G07'][0]['failure'], '追溯方向误判')
        self.assertIn('反向', diagnostic('G07', self.diagnostics))
        self.assertIn('口语', diagnostic('D02', self.diagnostics))
        self.assertIn('新问题', diagnostic('C01', self.diagnostics))

    def test_independent_session_totals(self):
        main = {k: self.scores[k] for k in self.cases}
        failures = {k for k, ts in main.items() if any(not t['correct'] for t in ts)}
        self.assertEqual(sorted(failures), self.metrics['main']['errors'])
        self.assertEqual(sum(self.metrics['first_failure'].values()), len(failures))
        self.assertEqual(sum(x['sessions']['total'] for x in self.metrics['by_group'].values()), 120)
        self.assertEqual(self.metrics['main']['sessions']['n'], 90)
        self.assertEqual(sum(len(t['citations']) for k in main for t in self.runs[k]), 130)
        self.assertEqual(self.metrics['main_turns']['sufficient']['total'], 86)
        self.assertEqual(self.metrics['retrieval']['correct']['total'], 60)
        self.assertTrue(self.scores['RN49'][0]['correct'])
        self.assertIn('N49', failures)

    def test_embedded_data_does_not_create_markup(self):
        turns = copy.deepcopy(self.runs)
        payload = '</script><i>不可执行</i>'
        turns['C01'][0]['answer'] = payload
        html = render(self.cases, turns, self.rows, self.scores, self.notes,
                      self.metrics, '2026-12-29', self.diagnostics)
        self.assertNotIn(payload, html)
        data = json.loads(html.split('id="records">',1)[1].split('</script>',1)[0])
        self.assertEqual(len(data['items']), 150)
        self.assertTrue(all(item['failure'] for item in data['items'][:30]))
        self.assertEqual(data['items'][0]['turns'][0]['answer'], payload)
        self.assertIn('引文不支持所问', next(i for i in data['items'] if i['key']=='C14')['reasons'])


if __name__ == '__main__':
    unittest.main()
