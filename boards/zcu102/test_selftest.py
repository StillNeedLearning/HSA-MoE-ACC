"""Offline tests of the ZCU102 mock/control skeleton, not of any physical device."""
import copy
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('zcu102_selftest', Path(__file__).with_name('selftest.py'))
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)
OUT = None


def start(t):
    s.prepare(t, 8)
    t.reg_write(s.R.R_CTRL, s.R.CTRL_CLEAR)
    t.reg_write(s.R.R_CTRL, s.R.CTRL_RUN)


class SelftestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global OUT
        OUT = ROOT / 'output/zcu102-selftest-tests' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        OUT.mkdir(parents=True, exist_ok=False)

    def test_normal_delayed_write_and_scratch_restore(self):
        t = s.MockTransport()
        original = t.registers[s.R.R_SCRATCH]
        r = s.exercise(t)
        self.assertTrue(r['passed'], r)
        self.assertEqual(r['actual_hex'], '01028000')
        self.assertEqual(t.registers[s.R.R_SCRATCH], original)
        statuses = [e['value'] for e in r['events'] if e['op'] == 'reg_read' and e['offset'] == s.R.R_STATUS]
        self.assertTrue(any(x & s.R.ST_HALTED and not x & s.R.ST_WR_IDLE for x in statuses))
        order = [e['op'] for e in r['events']]
        self.assertLess(order.index('device_writes_landed'), order.index('sync_for_cpu'))
        self.assertLess(order.index('sync_for_cpu'), order.index('read_output'))
        self.assertTrue(s.audit_events(r['events']))

    def test_halted_alone_does_not_allow_read_or_sync(self):
        for method in ('read_output', 'sync_for_cpu'):
            t = s.MockTransport()
            start(t)
            t.reg_read(s.R.R_STATUS)
            status = t.reg_read(s.R.R_STATUS)
            self.assertTrue(status & s.R.ST_HALTED)
            self.assertFalse(status & s.R.ST_WR_IDLE)
            self.assertEqual(t.cpu_memory[s.OUTPUT], b'OLD!')
            with self.subTest(method=method), self.assertRaises(RuntimeError):
                getattr(t, method)()

    def test_wr_idle_still_requires_cpu_sync(self):
        t = s.MockTransport()
        start(t)
        s.poll(t, s.R.ST_HALTED, s.R.ST_HALTED, 8, 'halt')
        s.poll(t, s.R.ST_WR_IDLE, s.R.ST_WR_IDLE, 8, 'drain')
        self.assertEqual(t.device_memory[s.OUTPUT], s.EXPECTED)
        self.assertEqual(t.cpu_memory[s.OUTPUT], b'OLD!')
        with self.assertRaises(RuntimeError):
            t.read_output()
        t.sync_for_cpu()
        self.assertEqual(t.read_output(), s.EXPECTED)

    def test_input_must_be_visible_before_load(self):
        t = s.MockTransport()
        t.reg_read(s.R.R_STATUS)
        t.mem_write(s.PROGRAM, s.COMMAND)
        t.mem_write(s.INPUT, s.PAYLOAD)
        t.reg_write(s.R.R_PROG_ADDR, s.PROGRAM)
        t.reg_write(s.R.R_PROG_N, 1)
        with self.assertRaises(RuntimeError):
            t.reg_write(s.R.R_CTRL, s.R.CTRL_LOAD)

    def test_stop_does_not_cancel_pending_writes(self):
        t = s.MockTransport()
        start(t)
        t.reg_write(s.R.R_CTRL, 0)
        self.assertTrue(t.pending)
        with self.assertRaises(RuntimeError):
            t.mem_write(s.INPUT, b'new')
        for cmd in (s.R.CTRL_LOAD, s.R.CTRL_RUN):
            with self.subTest(cmd=cmd), self.assertRaises(RuntimeError):
                t.reg_write(s.R.R_CTRL, cmd)
        s.poll(t, s.R.ST_WR_IDLE, s.R.ST_WR_IDLE, 8, 'stop drain', ignore_errors=True)
        t.mem_write(s.INPUT, b'new')

    def test_timeout_abort_then_drain(self):
        r = s.exercise(s.MockTransport('halt-timeout'))
        self.assertFalse(r['passed'])
        self.assertEqual(r['status'], 'timeout')
        self.assertTrue(r['cleanup']['quiesced'])
        self.assertFalse(any(e['op'] == 'read_output' for e in r['events']))
        stop = next(i for i, e in enumerate(r['events'])
                    if e['op'] == 'reg_write' and e['offset'] == s.R.R_CTRL and e['value'] == 0)
        self.assertTrue(any(e['op'] == 'device_writes_landed' for e in r['events'][stop + 1:]))

    def test_failed_drain_quarantines_transport(self):
        t = s.MockTransport('write-timeout')
        r = s.exercise(t)
        self.assertFalse(r['passed'])
        self.assertFalse(r['cleanup']['quiesced'])
        self.assertTrue(t.quarantined)
        self.assertFalse(any(e['op'] == 'read_output' for e in r['events']))
        with self.assertRaises(RuntimeError):
            t.mem_write(s.INPUT, b'blocked')

    def test_axi_error_without_error_bit_is_failure(self):
        r = s.exercise(s.MockTransport('axi-error'))
        self.assertFalse(r['passed'])
        self.assertEqual(r['status'], 'error')
        self.assertIn('device error', r['error'])
        self.assertTrue(r['cleanup']['quiesced'])
        self.assertFalse(any(e['op'] == 'read_output' for e in r['events']))

    def test_bad_identity_profile_and_calibration(self):
        for field in ('id', 'regmap', 'calibration'):
            t = s.MockTransport()
            if field == 'id':
                t.registers[s.R.R_ID] = 0
            elif field == 'regmap':
                t.registers[s.R.R_REGMAP] = s.R.UNMAPPED
            else:
                t.calibrated = False
            r = s.exercise(t)
            with self.subTest(field=field):
                self.assertFalse(r['passed'])
                self.assertFalse(any(e['op'] == 'mem_write' for e in r['events']))
                if field != 'calibration':
                    self.assertFalse(any(e['op'] == 'reg_write' for e in r['events']))

    def test_output_mismatch_is_failure(self):
        t = s.MockTransport()
        actual_reader = t.read_output
        def wrong():
            actual_reader()
            return b'BAD!'
        t.read_output = wrong
        r = s.exercise(t)
        self.assertFalse(r['passed'])
        self.assertIn('output mismatch', r['error'])
        self.assertTrue(r['cleanup']['quiesced'])

    def test_event_auditor_rejects_reordered_calls(self):
        good = s.exercise(s.MockTransport())['events']
        for op in ('sync_for_cpu', 'read_output'):
            events = copy.deepcopy(good)
            event = next(e for e in events if e['op'] == op)
            events.remove(event)
            run = next(i for i, e in enumerate(events) if e['op'] == 'reg_write'
                       and e['offset'] == s.R.R_CTRL and e['value'] == s.R.CTRL_RUN)
            events.insert(run + 1, event)
            for i, e in enumerate(events):
                e['seq'] = i
            with self.subTest(op=op), self.assertRaises(RuntimeError):
                s.audit_events(events)

    def test_cli_validation_failures_and_no_overwrite(self):
        def cli(name, extra):
            return subprocess.run([sys.executable, str(Path(__file__).with_name('selftest.py')),
                                   *extra, '--output', str(OUT / name)], capture_output=True,
                                  text=True, cwd=ROOT, timeout=30,
                                  env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        p = cli('normal', ['--dry-run'])
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        path = OUT / 'normal/report.json'
        raw = path.read_bytes()
        d = json.loads(raw)
        self.assertTrue(d['passed'])
        self.assertEqual(d['evidence'], 'synthetic')
        self.assertIsNone(d['condition']['clock_khz'])
        self.assertIsNone(d['samples'][0]['pl_runs'])
        validation = json.loads((OUT / 'normal/validation/report.json').read_bytes())
        self.assertTrue(validation['passed'])
        self.assertEqual(validation['inputs'][0]['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertNotEqual(cli('normal', ['--dry-run']).returncode, 0)
        self.assertEqual(raw, path.read_bytes())
        self.assertEqual(cli('no-hardware-mode', []).returncode, 2)
        self.assertFalse((OUT / 'no-hardware-mode').exists())
        self.assertEqual(cli('invalid-budget', ['--dry-run', '--poll-budget', '0']).returncode, 2)
        for scenario in s.SCENARIOS[1:]:
            p = cli(scenario, ['--dry-run', '--scenario', scenario])
            with self.subTest(scenario=scenario):
                self.assertEqual(p.returncode, 1, p.stderr + p.stdout)
                failed = json.loads((OUT / scenario / 'report.json').read_bytes())
                self.assertFalse(failed['passed'])
                self.assertFalse(json.loads((OUT / scenario / 'validation/report.json').read_bytes())['passed'])


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(SelftestTests))
    report = {'passed': result.wasSuccessful(), 'evidence': 'synthetic', 'tests_run': result.testsRun,
              'failures': [str(t) for t, _ in result.failures], 'errors': [str(t) for t, _ in result.errors],
              'details': [trace for _, trace in result.failures + result.errors],
              'source_sha256': {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in (Path(__file__), Path(__file__).with_name('selftest.py'),
                                          Path(__file__).with_name('README.md'))}}
    (OUT / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('report:', OUT / 'report.json')
    raise SystemExit(0 if result.wasSuccessful() else 1)
