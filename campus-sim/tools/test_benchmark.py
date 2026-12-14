"""Offline checks of the dispatch benchmark, including the production parser."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import agent
import bench_lfm3 as bench
import bench_report as report


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads(bench.SUITE.read_text())
        self.cases = {c['id']: c for c in self.spec['cases']}

    def test_expected_decisions_can_pass_the_real_parser(self):
        bench.check_suite(self.spec)
        for case in self.cases.values():
            with self.subTest(case=case['id']):
                body, links = bench.inputs(case)
                tools = []
                for uid, name, args in case['expect'] or [(None,'UNKNOWN',{})]:
                    params = dict(args)
                    if uid and name not in ('drive','fly'):
                        params['agent_id'] = uid
                    tools.append(dict(type='function',function=dict(name=name,arguments=json.dumps(params))))
                data = dict(choices=[dict(finish_reason='tool_calls',message=dict(tool_calls=tools))])
                decision = agent.parse_decision(data,body)
                actual = bench.resolve(links,body,case['text'],*decision)
                self.assertTrue(bench.score(case['expect'],actual))

    def test_answers_never_reach_the_model(self):
        case = self.cases['nav02']
        def request(c):
            return agent.local_request(bench.inputs(c)[0])
        self.assertEqual(request(case),request(dict(case,expect=[],group='altered',id='other')))

    def test_state_resets(self):
        def snapshot(key):
            return bench.inputs(self.cases[key])[0].states
        self.assertEqual(snapshot('state01')['drone-01']['sim_battery_pct'],10)
        self.assertEqual(snapshot('state02')['drone-01']['sim_battery_pct'],95)
        def location(key):
            return next(item['site'] for item in snapshot(key)['rover-01']['cargo'] if item['id']=='MED8')
        self.assertEqual(location('cargo02'),'MEDBAY')
        self.assertEqual(location('cargo01'),'DOCK')

    def test_waypoints_and_order(self):
        task = self.cases['nav02']['expect']
        self.assertFalse(bench.score(task,[['rover-01','drive',dict(sites=['CHARGER','DOCK'])]]))
        self.assertTrue(bench.score(task,[['rover-01','navigate',dict(sites=['DOCK'])]]))
        self.assertFalse(bench.score(task,[['drone-01','fly',dict(sites=['DOCK'])]]))
        pair = self.cases['pair02']['expect']
        self.assertTrue(bench.score(pair,pair[::-1]))
        self.assertFalse(bench.score(pair,pair[:1]))

    def test_only_explicit_refusal_counts(self):
        self.assertTrue(bench.score([],[]))
        self.assertFalse(bench.score([],None))
        self.assertFalse(bench.score(self.cases['nav01']['expect'],[]))

    def test_duplicate_case_id(self):
        self.spec['cases'].append(self.cases['nav01'])
        with self.assertRaises(ValueError):
            bench.check_suite(self.spec)

    def test_report_excludes_cold_and_rejects_partial_runs(self):
        with TemporaryDirectory() as d:
            folder = Path(d)
            (folder/'meta.json').write_text(json.dumps(dict(started='test',weights='test',server='test')))
            data = folder/'decisions.jsonl'
            def row(case):
                r = dict.fromkeys(report.FIELDS,1)
                r.update(case=case,actual=case.get('expect',[]),
                         response=dict(choices=[dict(message=dict(content='UNKNOWN'))],
                                       timings=dict(predicted_per_second=1)))
                if 'expect' in case:
                    r.update(passed=True,decision='UNKNOWN' if not r['actual'] else 'drive')
                else:
                    r['elapsed_ms'] = 100000
                return json.dumps(r)+'\n'
            data.write_text(row(self.spec['cold']))
            with self.assertRaises(ValueError):
                report.render(folder,self.spec)
            with data.open('a') as f:
                f.writelines(row(c) for c in self.spec['cases'])
            result = report.render(folder,self.spec)
            self.assertEqual(result['total'],18)
            self.assertEqual(result['correct'],18)
            self.assertEqual(result['p95_ms'],1)
            self.assertEqual(result['refused'],4)
