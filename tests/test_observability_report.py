"""Small offline arithmetic/contract tests; all measurement data is synthetic."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('observability_report', ROOT / 'tools/observability_report.py')
reporter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reporter)
OUT = None


def fixture():
    """Known numbers, not a measurement of Qwen or any physical board."""
    def snap(values):
        return {'reset_id': 'synthetic-reset-1', 'consistent': True, 'values': values}
    samples = []
    for i in range(1, 4):
        samples.append({
            'request_id': f'req-{i}', 'session_id': f'session-{i}', 'status': 'ok', 'warmup': False,
            'output_tokens': 3,
            'timing': {'ttft_ms': i * 10, 'prefill_host_ms': i * 8 if i < 3 else None,
                       'decode_step_ms': [i * 2, i * 4], 'inter_token_ms': [i * 2 + 1, i * 4 + 1]},
            'pl_runs': [{'run_id': f'run-{i}', 'phase': 'prefill', 'cycles': 1000,
                         'completion': {'halted': True, 'wr_idle': True, 'output_visible': True},
                         'counters': {'regmap': 3, 'scope': 'run_only', 'dram_beat_bytes': 64,
                                      'before': snap({'UPTIME': 100, 'MXU_BUSY': 50, 'DRAM_RD': 10}),
                                      'after': snap({'UPTIME': 1100, 'MXU_BUSY': 550, 'DRAM_RD': 12})}}],
            'experts': {'lookups': 8 * i, 'hits': 8 * i - 2, 'misses': 2, 'refill_bytes': 2048, 'wait_ms': 2},
            'transfers': [{'path': 'pc_ps', 'direction': 'write', 'bytes': i * 1000, 'elapsed_ms': i * i * 10}]
        })
    # Excluded records intentionally contain no performance payload.
    samples.extend([{'request_id': 'warm', 'session_id': 'warm', 'status': 'ok', 'warmup': True},
                    {'request_id': 'failed', 'session_id': 'failed', 'status': 'timeout', 'warmup': False}])
    digest = hashlib.sha256((ROOT / 'tools/observability_report.py').read_bytes()).hexdigest()
    return {'schema_version': 'observability-v1', 'evidence': 'synthetic',
            'condition': {'target': 'SYNTHETIC-NO-BOARD', 'implementation_id': 'fixture-v1',
                          'quantization': 'int8', 'cache_state': 'cold', 'clock_khz': 100000,
                          'model': {'id': 'synthetic', 'revision': 'fixture-v1', 'weights_sha256': '0' * 64},
                          'workload': {'prompt': 'synthetic', 'prompt_token_ids': [1, 2],
                                       'max_new_tokens': 3, 'sampling': 'greedy', 'batch_size': 1,
                                       'context_capacity': 16, 'prefill_chunk': 2},
                          'architecture': {'S': 1, 'D': 128},
                          'environment': {'python': sys.version.split()[0], 'fixture': True},
                          'transport': {'kind': 'synthetic', 'protocol': 'fixture-v1'}},
            'provenance': {'source_sha256': {'tools/observability_report.py': digest},
                           'bitstream_sha256': None}, 'samples': samples}


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global OUT
        OUT = ROOT / 'output/observability-tests' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        OUT.mkdir(parents=True, exist_ok=False)

    def test_manual_statistics(self):
        r = reporter.summarize(fixture())
        self.assertEqual(r['metrics']['ttft_ms'], {'n': 3, 'missing': 0, 'mean': 20,
                                                 'p50': 20, 'p95': 30, 'min': 10, 'max': 30})
        self.assertEqual(r['metrics']['decode_step_ms']['n'], 6)
        self.assertEqual(r['metrics']['decode_step_ms']['mean'], 6)
        self.assertEqual(r['metrics']['prefill_host_ms']['missing'], 1)
        self.assertEqual(r['requests']['excluded'], {'warmup': 1, 'error': 0, 'timeout': 1})
        self.assertEqual(r['experts']['hit_rate'], .875)
        self.assertEqual(r['experts']['totals']['refill_bytes'], 6144)
        self.assertAlmostEqual(r['links']['pc_ps_write']['service_Bps'], 6000000 / 140)
        self.assertIsNone(r['links']['pc_ps_read']['service_Bps'])
        run = r['pl_runs'][0]
        self.assertEqual(run['device_ms'], .01)
        self.assertEqual(run['dram_read_bytes'], 128)
        self.assertEqual(run['dram_read_Bps'], 12800000)
        self.assertEqual(run['utilization']['MXU_BUSY'], .5)
        self.assertAlmostEqual(r['metrics']['generation_tokens_per_s']['max'], 250)

    def test_empty_statistics(self):
        self.assertEqual(reporter.stats([], 2)['missing'], 2)
        self.assertIsNone(reporter.stats([], 2)['p95'])
        self.assertEqual(reporter.stats([7], 1)['p95'], 7)

    def test_nullable_dense_isa(self):
        d = fixture()
        d['evidence'] = 'isa'
        d['condition']['clock_khz'] = None
        for s in d['samples'][:3]:
            s.update(pl_runs=None, experts=None, transfers=None)
            s['timing']['decode_step_ms'] = None
        r = reporter.summarize(d)
        self.assertEqual(r['experts']['missing'], 3)
        self.assertIsNone(r['experts']['hit_rate'])
        self.assertIsNone(r['experts']['totals'])
        self.assertEqual(r['metrics']['decode_step_ms']['missing'], 6)
        self.assertEqual(r['metrics']['pl_request_total_ms']['missing'], 3)

    def test_zero_generation(self):
        d = fixture()
        s = d['samples'][0]
        s['output_tokens'] = 0
        s['timing'].update(ttft_ms=None, decode_step_ms=[], inter_token_ms=[])
        r = reporter.summarize(d)
        self.assertEqual(r['metrics']['ttft_ms']['missing'], 1)

    def test_invalid_values_and_cardinality(self):
        for value in (-1, float('nan'), float('inf'), True, '10'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                d = fixture()
                d['samples'][0]['timing']['ttft_ms'] = value
                reporter.summarize(d)
        for field in ('decode_step_ms', 'inter_token_ms'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                d = fixture()
                d['samples'][0]['timing'][field] = [1]
                reporter.summarize(d)
        d = fixture()
        d['samples'][0]['transfers'][0]['elapsed_ms'] = 0
        with self.assertRaises(ValueError):
            reporter.summarize(d)

    def test_reset_wrap_and_bad_snap(self):
        for mutation in ('reset', 'decrease', 'inconsistent', 'version', 'busy'):
            d = fixture()
            c = d['samples'][0]['pl_runs'][0]['counters']
            if mutation == 'reset':
                c['after']['reset_id'] = 'new-reset'
            elif mutation == 'decrease':
                c['after']['values']['DRAM_RD'] = 0
            elif mutation == 'inconsistent':
                c['after']['consistent'] = False
            elif mutation == 'version':
                c['regmap'] = 2
                c['before']['values']['MXU_STARVE'] = 0
                c['after']['values']['MXU_STARVE'] = 1
            else:
                c['after']['values']['MXU_BUSY'] = 2000
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                reporter.summarize(d)

    def test_completion_and_board_provenance(self):
        for field in ('halted', 'wr_idle', 'output_visible'):
            d = fixture()
            d['samples'][0]['pl_runs'][0]['completion'][field] = False
            with self.subTest(field=field), self.assertRaises(ValueError):
                reporter.summarize(d)
        d = fixture()
        d['evidence'] = 'board'
        with self.assertRaises(ValueError):
            reporter.summarize(d)

    def test_experts_and_identifiers(self):
        d = fixture()
        d['samples'][0]['experts']['hits'] = 7
        with self.assertRaises(ValueError):
            reporter.summarize(d)
        d = fixture()
        d['samples'][1]['request_id'] = 'req-1'
        with self.assertRaises(ValueError):
            reporter.summarize(d)
        d = fixture()
        d['samples'][1]['pl_runs'][0]['run_id'] = 'run-1'
        with self.assertRaises(ValueError):
            reporter.summarize(d)

    def test_comparison_and_missing_coverage(self):
        a, b = fixture(), fixture()
        b['condition']['implementation_id'] = 'fixture-v2'
        for s in b['samples'][:3]:
            s['timing']['ttft_ms'] /= 2
        left, right = reporter.summarize(a), reporter.summarize(b)
        with self.assertRaises(ValueError):
            reporter.compare(left, right)
        r = reporter.compare(left, right, ['implementation_id'])
        self.assertEqual(r['metrics']['ttft_ms']['mean_change_pct'], -50)
        self.assertIsNone(r['metrics']['prefill_host_ms']['mean_delta'])
        self.assertEqual(r['experts']['hit_rate']['delta'], 0)
        b['samples'][0]['pl_runs'] = None
        b['samples'][0]['experts'] = None
        b['samples'][0]['transfers'] = None
        r = reporter.compare(left, reporter.summarize(b), ['implementation_id'])
        self.assertIsNone(r['metrics']['pl_prefill_ms']['mean_delta'])
        self.assertIsNone(r['experts']['hit_rate']['delta'])
        self.assertIsNone(r['link_service_Bps']['pc_ps_write']['delta'])

    def test_refuse_mixed_conditions(self):
        left = reporter.summarize(fixture())
        for field, value in [('cache_state', 'warm'), ('target', 'other'), ('evidence', 'rtl')]:
            d = fixture()
            (d if field == 'evidence' else d['condition'])[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                reporter.compare(left, reporter.summarize(d), ['implementation_id'])
        d = fixture()
        d['condition']['workload']['prompt_token_ids'] = [3, 4]
        with self.assertRaises(ValueError):
            reporter.compare(left, reporter.summarize(d))

    def test_cli_and_no_overwrite(self):
        base = OUT / 'baseline.json'
        candidate = OUT / 'candidate.json'
        a, b = fixture(), fixture()
        b['condition']['implementation_id'] = 'fixture-v2'
        for s in b['samples'][:3]:
            s['timing']['ttft_ms'] /= 2
        base.write_text(json.dumps(a), encoding='utf-8')
        candidate.write_text(json.dumps(b), encoding='utf-8')
        def cli(name, extra):
            return subprocess.run([sys.executable, str(ROOT / 'tools/observability_report.py'), *extra,
                                   '--output', str(OUT / name)], cwd=ROOT, capture_output=True, text=True,
                                  env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}, timeout=20)
        args = [str(base), str(candidate), '--vary', 'implementation_id']
        p = cli('comparison', args)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        path = OUT / 'comparison/report.json'
        old = path.read_bytes()
        self.assertTrue(json.loads(old)['passed'])
        self.assertNotEqual(cli('comparison', args).returncode, 0)
        self.assertEqual(old, path.read_bytes())
        p = cli('rejected', [str(base), str(candidate)])
        self.assertEqual(p.returncode, 1)
        self.assertFalse(json.loads((OUT / 'rejected/report.json').read_bytes())['passed'])
        malformed = OUT / 'malformed.json'
        malformed.write_text('{"bad":NaN}', encoding='utf-8')
        self.assertEqual(cli('malformed', [str(malformed)]).returncode, 1)
        self.assertEqual(cli('single', [str(base)]).returncode, 0)


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ContractTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    record = {'passed': result.wasSuccessful(), 'evidence': 'synthetic', 'tests_run': result.testsRun,
              'failures': [str(t) for t, _ in result.failures], 'errors': [str(t) for t, _ in result.errors],
              'details': [trace for _, trace in result.failures + result.errors],
              'source_sha256': {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in [ROOT / 'tools/observability_report.py', Path(__file__)]}}
    (OUT / 'report.json').write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('report:', OUT / 'report.json')
    raise SystemExit(0 if result.wasSuccessful() else 1)
