"""Measured INA226 idle/load/recovery windows for the accepted Shell BIST.

Never loads firmware, binds a driver, writes a sensor, or borrows historical
token throughput to manufacture energy efficiency. Qwen is unavailable while
the different Shell/BIST CSR ABI is loaded. Model energy metrics remain null.
"""

import argparse
import contextlib
import ctypes
import hashlib
import importlib.util
import json
import math
import mmap
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import power_monitor as pm


HELPER_SHA = '8b2fdb836bad186739704dab351a99f7f5c7fff17012a74e18cf882f4a41a6ba'


def git_info():
    try:
        return subprocess.check_output(['git', 'rev-parse', 'HEAD'], stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def efficiency(energy_j, output_tokens, elapsed_s, scope):
    """Only call with energy and actual tokens from the SAME decode interval."""
    empty = {'power_w': None, 'tok_per_s': None, 'joules_per_token': None, 'tokens_per_joule': None, 'scope': scope}
    if energy_j is None or output_tokens is None:
        return empty
    if not (math.isfinite(energy_j) and energy_j > 0 and type(output_tokens) is int and output_tokens > 0
            and math.isfinite(elapsed_s) and elapsed_s > 0 and scope):
        raise ValueError('Positive measured energy, actual tokens, matching duration and scope required')
    return dict(power_w=energy_j / elapsed_s, tok_per_s=output_tokens / elapsed_s,
                joules_per_token=energy_j / output_tokens, tokens_per_joule=output_tokens / energy_j, scope=scope)


def compare_windows(before, active, after):
    a, b, c = [window['summary']['time_weighted_power_w'] for window in (before, active, after)]
    if a is None or b is None or c is None:
        return {'active_minus_initial_idle_w': None, 'recovery_minus_initial_idle_w': None}
    return {'active_minus_initial_idle_w': b - a, 'recovery_minus_initial_idle_w': c - a}


class ShellLoad:
    """Reuse the accepted native STR, fence, reference transform and drain checks.

    Repeated jobs are host-scheduled, not a full-bandwidth saturating DMA engine.
    Rows/second and counters describe BIST only, never model tokens/second.
    """
    def __init__(self, helper):
        if sha(helper) != HELPER_SHA:
            raise ValueError('Shell helper is not the frozen dual-snapshot-accepted revision')
        spec = importlib.util.spec_from_file_location('power_shell_helper', helper)
        self.s = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.s)
        self.stack = contextlib.ExitStack()
        self.verified = False
        try:
            self.boot = self.s.board_preflight()
            self.fence = self.s.Fence()
            self.fd = os.open('/dev/mem', os.O_RDWR | os.O_SYNC)
            self.stack.callback(os.close, self.fd)
            self.ps = self.s.ps_preflight(self.fd)
            self.csr = self.stack.enter_context(mmap.mmap(self.fd, 4096, offset=self.s.CSR))
            self.memory = self.stack.enter_context(mmap.mmap(self.fd, self.s.SPAN, offset=self.s.DDR))
            self.identity = {key: self.read(offset) for key, offset in [('id', 0), ('abi', 4), ('geometry', 0x40)]}
            self.s.need(self.identity == dict(id=self.s.ID, abi=self.s.ABI, geometry=self.s.GEOMETRY), 'Wrong BIST ABI')
            self.verified = True
            self.stop()
            self.write(0x10, 0)
            self.write(0x14, 1)
            args = self.s.args_for(1024, 2048, 3, 256, 0)
            for index, value in enumerate(args):
                self.write(0x60 + index * 4, value)
            self.expected = []
            for channel in range(2):
                data = b''.join(bytes((b + row * 7 + channel * 31) & 255 for b in range(64)) for row in range(256))
                reference = b''.join(self.s.reference(data[row * 64:(row + 1) * 64], channel, row, 0, bytes(64))
                                     for row in range(256))
                source = channel * self.s.CHANNEL + 1024 * 64
                dest = channel * self.s.CHANNEL + 2048 * 64
                self.memory[source:source + len(data)] = data
                self.memory[dest:dest + len(data)] = bytes(len(data))
                self.fence()
                self.s.need(self.memory[source:source + len(data)] == data, 'DDR init mismatch')
                self.expected.append((source, dest, data, reference))
        except BaseException:
            self.close()
            raise

    def read(self, offset):
        self.fence()
        value = ctypes.c_uint32.from_buffer(self.csr, offset).value
        self.fence()
        return value

    def write(self, offset, value):
        self.fence()
        self.s.mmio_write32(self.fence.store32, self.csr, offset, value)

    def wait(self, value, count=None):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = self.read(12)
            self.s.need(not status & 0x12, 'BIST error; DDR remains quarantined')
            if status & 0xe9 == value and (count is None or self.read(0x20) == count):
                return
        raise RuntimeError('BIST timeout; do not reload firmware or reuse DDR')

    def stop(self):
        self.write(8, 0)
        self.wait(0x69)

    def run(self, duration):
        self.stop()
        self.write(8, 4)
        jobs = 0
        start = time.monotonic_ns()
        deadline = time.monotonic() + duration
        try:
            while time.monotonic() < deadline:
                self.write(8, 1)
                jobs += 1
                self.wait(0xe9, jobs * 512)
                self.stop()
            ended = time.monotonic_ns()
            self.fence()
            for source, dest, data, reference in self.expected:
                self.s.need(self.memory[source:source + len(data)] == data, 'Source changed')
                self.s.need(self.memory[dest:dest + len(data)] == reference, 'Dual-HP data mismatch')
            perf = self.s.perf_snapshot(self.read, self.write)
            self.s.need(perf[0]['commits'] == jobs and perf[1]['commits'] == jobs * 512, 'BIST counter mismatch')
            elapsed = (ended - start) / 1e9
            busy = perf[1]['busy_cycles'] / self.ps['pl0_rate_hz']
            self.s.need(0 <= busy <= elapsed, 'Counter/time interval mismatch')
            return {'evidence': 'board', 'jobs': jobs, 'rows': jobs * 512, 'rows_per_job_per_channel': 256,
                    'started_monotonic_ns': start, 'ended_monotonic_ns': ended, 'duration_s': elapsed,
                    'perf': perf, 'hardware_busy_s': busy, 'hardware_busy_fraction': busy / elapsed,
                    'verified_source_and_destination': True, 'output_tokens': None,
                    'scope': 'Host-scheduled repeated dual-HP BIST; includes gaps; not maximum DDR throughput'}
        finally:
            self.stop()

    def close(self):
        try:
            if self.verified:
                self.stop()
        finally:
            self.stack.close()


def window(inventory, duration, interval, load=None):
    sampler = pm.PowerSampler(inventory, interval=interval).start()
    try:
        if load:
            workload = load.run(duration)
        else:
            time.sleep(duration)
            workload = {'scope': 'Instrumented Linux idle: sysfs sampling remains active'}
    finally:
        result = sampler.stop()
    if result['summary']['duration_s'] < 5:
        raise RuntimeError('Observed sample window shorter than five seconds')
    result['workload'] = workload
    return result


def benchmark(args, out):
    report = {'schema': 'zcu102-power-v1', 'evidence': 'board', 'passed': False, 'utc': pm.utc(),
              'scope': pm.SCOPE, 'board_input_power_w': None, 'windows': {}, 'git': git_info(),
              'sources_sha256': {Path(__file__).name: sha(__file__), 'power_monitor.py': sha(pm.__file__)}}
    try:
        if platform.system() != 'Linux' or platform.machine().lower() not in ('aarch64', 'arm64'):
            raise RuntimeError('Run on the actual ZCU102 Linux board')
        report['boot_id'] = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        report['kernel'] = platform.release()
        report['inventory'] = pm.probe()
        report['qwen'] = {'status': 'not-measured', 'reason': 'Current Shell/BIST ABI is not Qwen inference firmware',
                          'legacy_device_present': Path('/dev/otpu_linux').exists(),
                          'fp4-subvocab': efficiency(None, None, 0, pm.SCOPE),
                          'mixed-subvocab': efficiency(None, None, 0, pm.SCOPE)}
        if not any(n['reference'] and n['power_input'] for n in report['inventory']['nodes']):
            raise RuntimeError('No INA226 power hwmon nodes; stop without estimates or driver changes')
        pm.select_rails(report['inventory'])
        save(out / 'report.json', report)
        if args.probe_only:
            report['windows']['idle_probe'] = window(report['inventory'], args.duration, args.interval)
        else:
            if os.geteuid() != 0 or not args.shell_helper:
                raise RuntimeError('Shell load requires root in your own terminal and --shell-helper')
            import fcntl
            with open('/run/hsa-shell-bringup.lock', 'a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                load = ShellLoad(args.shell_helper)
                try:
                    report['identity'], report['ps_preflight'] = load.identity, load.ps
                    report['helper_sha256'] = sha(args.shell_helper)
                    for name, active in [('idle_before', None), ('shell_active', load), ('idle_after', None)]:
                        report['windows'][name] = window(report['inventory'], args.duration, args.interval, active)
                        save(out / 'report.json', report)
                    report['comparison'] = compare_windows(*(report['windows'][key] for key in (
                        'idle_before', 'shell_active', 'idle_after')))
                finally:
                    load.close()
        if Path('/proc/sys/kernel/random/boot_id').read_text().strip() != report['boot_id']:
            raise RuntimeError('Board rebooted during measurement')
        report['passed'] = True
    except Exception as exc:
        report['error'] = type(exc).__name__ + ': ' + str(exc)
    finally:
        save(out / 'report.json', report)
    print(json.dumps({'passed': report['passed'], 'report': str(out / 'report.json')}), flush=True)
    return 0 if report['passed'] else 1


class BenchmarkTests(unittest.TestCase):
    def test_efficiency(self):
        result = efficiency(10, 20, 5, 'synthetic fixture')
        self.assertEqual(result['power_w'], 2)
        self.assertEqual(result['joules_per_token'], .5)
        self.assertEqual(result['tokens_per_joule'], 2)
        self.assertIsNone(efficiency(None, None, 0, 'missing')['power_w'])
        for energy, tokens, duration in [(0, 1, 1), (1, 0, 1), (1, 1, 0), (float('nan'), 1, 1)]:
            with self.assertRaises(ValueError):
                efficiency(energy, tokens, duration, 'synthetic fixture')

    def test_aggregation(self):
        samples = [{'monotonic_ns': int(t * 1e9), 'selected_power_w': p, 'rails': {}}
                   for t, p in [(0, 1), (1, 3), (3, 3)]]
        result = pm.summarize(samples)
        self.assertEqual(result['sampled_energy_j'], 8)
        self.assertEqual(result['time_weighted_power_w'], 8 / 3)
        samples[1]['selected_power_w'] = None
        self.assertIsNone(pm.summarize(samples)['sampled_energy_j'])

    def test_delta(self):
        def sample(value):
            return {'summary': {'time_weighted_power_w': value}}
        self.assertEqual(compare_windows(sample(1), sample(3), sample(2)),
                         {'active_minus_initial_idle_w': 2, 'recovery_minus_initial_idle_w': 1})
        self.assertIsNone(compare_windows(sample(None), sample(3), sample(2))['active_minus_initial_idle_w'])

    def test_no_git(self):
        for error in (OSError(), subprocess.CalledProcessError(1, 'git')):
            with patch('subprocess.check_output', side_effect=error):
                self.assertIsNone(git_info())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--self-test', action='store_true')
    mode.add_argument('--board', action='store_true')
    mode.add_argument('--probe-only', action='store_true', help='Read-only idle sampling, no root or MMIO')
    parser.add_argument('--shell-helper', type=Path)
    parser.add_argument('--duration', type=float, default=6)
    parser.add_argument('--interval', type=float, default=.1)
    parser.add_argument('--output-dir', type=Path)
    args = parser.parse_args()
    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(BenchmarkTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1
    if not math.isfinite(args.duration) or args.duration < 5:
        parser.error('Finite steady window >= 5 seconds required')
    out = args.output_dir or Path.cwd() / 'output' / ('zcu102-power-' + pm.stamp())
    out.mkdir(parents=True, exist_ok=False)
    return benchmark(args, out)


if __name__ == '__main__':
    raise SystemExit(main())
