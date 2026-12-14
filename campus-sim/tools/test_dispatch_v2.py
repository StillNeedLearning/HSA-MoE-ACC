"""Offline validation of the frozen dispatch-v2 labels and data split."""
from collections import Counter
import json
import re
import unittest

import agent
import bench_lfm3 as bench
from skill_dispatch import preflight


def oracle(plan):
    calls = []
    for uid, tool, args in plan or [(None, 'UNKNOWN', {})]:
        params = dict(args)
        if uid and tool not in ('drive', 'fly'):
            params['agent_id'] = uid
        fn = dict(name=tool, arguments=json.dumps(params))
        calls.append(dict(type='function', function=fn))
    return {'choices': [dict(finish_reason='tool_calls', message=dict(tool_calls=calls))]}


class DispatchV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = json.loads((bench.SUITE.parent / 'dispatch-v2.json').read_text())
        assert spec['version'] == 'dispatch-v2'
        cls.rows = spec['cases']

    def test_split_integrity(self):
        self.assertEqual(Counter(c['split'] for c in self.rows), {'dev': 100, 'test': 50})
        self.assertEqual(len(set(c['id'] for c in self.rows)), 150)
        families = {s: {c['family'] for c in self.rows if c['split'] == s} for s in ('dev','test')}
        self.assertTrue(families['dev'].isdisjoint(families['test']))
        for split in families:
            self.assertEqual(len({c['group'] for c in self.rows if c['split'] == split}), 8)
        old = json.loads(bench.SUITE.read_text())
        normalize = lambda c: re.sub(r'[\W_]+', '', c['text'].lower())
        seen = {normalize(c) for c in [old['cold'], *old['cases']]}
        for c in self.rows:
            key = normalize(c)
            self.assertTrue(key and key not in seen, c['id'])
            seen.add(key)

    def test_labels_and_alternatives(self):
        for c in self.rows:
            with self.subTest(case=c['id']):
                self.assertEqual(len(c['battery']), 2)
                self.assertTrue(all(0 <= p <= 100 for p in c['battery']))
                body, links = bench.inputs(c)
                unlabeled = {k:v for k,v in c.items() if k in ('text', 'battery', 'med8')}
                self.assertEqual(agent.local_request(body),agent.local_request(bench.inputs(unlabeled)[0]))
                plans = [c['expect'], *c.get('alternatives', [])]
                for i, plan in enumerate(plans):
                    self.assertEqual(bool(plan),bool(c['expect']))
                    self.assertFalse(any(bench.score(other,plan) for other in plans[:i]))
                    decision = agent.parse_decision(oracle(plan),body)
                    actual = bench.resolve(links,body,c['text'],*decision)
                    self.assertTrue(bench.score(plan,actual))
                    for uid,tool,args in plan:
                        if tool in ('pickup', 'deliver', 'unload'):
                            preflight(links[uid][2],body.states[uid],tool,args,None,c['text'])


if __name__ == '__main__':
    unittest.main()
