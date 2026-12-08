"""ZCU102 control-flow skeleton. Only --dry-run is implemented; no hardware access."""
import argparse
import hashlib
import importlib.util
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True  # loading upstream constants must not create upstream .pyc files
REGS_PATH = ROOT / 'third_party/opentpu/opentpu/host/regs.py'
spec = importlib.util.spec_from_file_location('zcu102_upstream_regs', REGS_PATH)
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)  # constants only; never imports Board or a device driver
PROGRAM, INPUT, OUTPUT = 0x1000, 0x2000, 0x3000  # fake address space, NOT ZCU102 physical addresses
COMMAND = b'SYNTHETIC_INCREMENT_BYTES'  # NOT OpenTPU ISA instructions
PAYLOAD = bytes([0, 1, 127, 255])
EXPECTED = bytes([1, 2, 128, 0])
ERRORS = R.ST_ERROR | R.ST_AXI_ERR | R.ST_WAIT_TO | R.ST_ECC_DED
SCENARIOS = ('normal', 'halt-timeout', 'write-timeout', 'axi-error')


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


class PollTimeout(TimeoutError):
    pass


class MockTransport:
    """Fake independent device memory / CPU cache and delayed write completion.

    Future adapters need reg_read/reg_write, mem_write, sync_for_device,
    sync_for_cpu and read_output; they also need a real time-based poll policy.
    This mock advances ONLY on status reads, so poll counts are not milliseconds.
    """
    def __init__(self, scenario='normal'):
        check(scenario in SCENARIOS, 'unknown scenario')
        self.scenario, self.events = scenario, []
        self.registers = {R.R_ID: R.ID_OTPU, R.R_REGMAP: 5, R.R_SCRATCH: 0x13579BDF}
        self.calibrated = True
        self.active = self.run_requested = self.pending = self.loading = self.loaded = False
        self.halted, self.quiet_observed, self.quarantined = True, False, False
        self.polls = self.drain_polls = self.load_polls = 0
        self.error = 0
        self.identified = False
        self.cpu_memory = {OUTPUT: b'OLD!'}
        self.device_memory = {OUTPUT: b'OLD!'}
        self.dirty, self.output_visible = False, False

    def event(self, op, **data):
        self.events.append({'seq': len(self.events), 'op': op, **data})

    def _advance(self):
        if self.loading:
            self.load_polls += 1
            if self.load_polls >= 2:
                self.loading, self.loaded = False, True
        if self.active:
            self.polls += 1
            if self.scenario == 'axi-error':
                self.error = R.ST_AXI_ERR  # also catch AXI_ERR without ST_ERROR
            if self.scenario != 'halt-timeout' and self.polls >= 2:
                self.active, self.halted = False, True
            return  # at the first HALTED, writes deliberately have NOT landed
        if self.pending:
            self.drain_polls += 1
            if self.scenario != 'write-timeout' and self.drain_polls >= 2:
                self.device_memory[OUTPUT] = bytes((b + 1) % 256 for b in self.device_memory[INPUT])
                self.pending = False
                self.event('device_writes_landed')

    def reg_read(self, offset):
        if offset == R.R_STATUS:
            self._advance()
            value = self.error | (R.ST_HALTED if self.halted else 0)
            value |= R.ST_WR_IDLE if not self.pending else 0
            value |= R.ST_RUN if self.run_requested else 0
            value |= R.ST_LOADING if self.loading else 0
            value |= (R.ST_CALIB0 | R.ST_CALIB1) if self.calibrated else 0
            self.quiet_observed = bool(value & R.ST_WR_IDLE)
        else:
            value = self.registers.get(offset, R.UNMAPPED)
        self.event('reg_read', offset=offset, value=value)
        return value

    def _writable(self):
        check(not self.quarantined, 'transport quarantined after failed drain')
        check(not self.active and not self.pending and self.quiet_observed,
              'must observe WR_IDLE before memory writes, LOAD or RUN')

    def reg_write(self, offset, value):
        self.event('reg_write', offset=offset, value=value)
        if offset != R.R_CTRL:
            check(offset in (R.R_SCRATCH, R.R_PROG_ADDR, R.R_PROG_N), 'unsupported mock register write')
            self.registers[offset] = value
            return
        if value == 0:
            self.active = self.run_requested = self.loading = False
            self.halted, self.quiet_observed = True, False
            # Pending device writes survive CTRL=0, just as the upstream contract requires.
        elif value == R.CTRL_CLEAR:
            self._writable()
            self.polls = 0  # no free-running counters are invented/cleared here
        elif value == R.CTRL_LOAD:
            self._writable()
            check(self.calibrated and not self.dirty, 'LOAD requires calibration and input visibility')
            check(self.registers.get(R.R_PROG_ADDR) == PROGRAM and self.registers.get(R.R_PROG_N) == 1,
                  'unexpected synthetic command descriptor')
            check(self.device_memory.get(PROGRAM) == COMMAND, 'command not visible to device')
            self.loading, self.loaded, self.load_polls = True, False, 0
        elif value == R.CTRL_RUN:
            self._writable()
            check(self.loaded and self.calibrated and not self.dirty, 'RUN requires loaded visible input')
            check(INPUT in self.device_memory, 'missing input')
            self.active = self.run_requested = self.pending = True
            self.halted = self.quiet_observed = self.output_visible = False
            self.polls = self.drain_polls = 0
        else:
            raise RuntimeError('unsupported CTRL value')

    def mem_write(self, address, data):
        self.event('mem_write', address=address, bytes=len(data))
        self._writable()
        check(address in (PROGRAM, INPUT), 'unexpected synthetic buffer')
        self.cpu_memory[address] = bytes(data)
        self.dirty = True

    def sync_for_device(self):
        self.event('sync_for_device')
        self._writable()
        self.device_memory.update(self.cpu_memory)
        self.dirty = False

    def sync_for_cpu(self):
        self.event('sync_for_cpu')
        check(self.halted and not self.pending and self.quiet_observed, 'output sync before HALTED/WR_IDLE')
        self.cpu_memory[OUTPUT] = self.device_memory[OUTPUT]
        self.output_visible = True

    def read_output(self):
        self.event('read_output')
        check(self.halted and not self.pending and self.quiet_observed and self.output_visible,
              'output read before completion or CPU synchronization')
        return self.cpu_memory[OUTPUT]


def poll(t, mask, expected, budget, label, ignore_errors=False):
    for _ in range(budget):
        status = t.reg_read(R.R_STATUS)
        if not ignore_errors:
            check(not status & ERRORS, f'{label}: device error STATUS={status:#x}')
        if status & mask == expected:
            return status
    raise PollTimeout(f'{label}: exhausted {budget} synthetic status polls')


def prepare(t, budget):
    check(t.reg_read(R.R_ID) == R.ID_OTPU, 'unexpected OpenTPU ID')
    check(t.reg_read(R.R_REGMAP) == 5, 'mock profile requires REGMAP 5; real profiles not implemented')
    t.identified = True
    status = poll(t, R.ST_WR_IDLE, R.ST_WR_IDLE, budget, 'initial WR_IDLE')
    check(status & (R.ST_CALIB0 | R.ST_CALIB1) == R.ST_CALIB0 | R.ST_CALIB1, 'memory not calibrated')
    original = t.reg_read(R.R_SCRATCH)
    try:
        t.reg_write(R.R_SCRATCH, 0xA55A5AA5)
        check(t.reg_read(R.R_SCRATCH) == 0xA55A5AA5, 'SCRATCH readback mismatch')
    finally:
        t.reg_write(R.R_SCRATCH, original)
    t.mem_write(PROGRAM, COMMAND)
    t.mem_write(INPUT, PAYLOAD)
    t.sync_for_device()
    t.reg_write(R.R_PROG_ADDR, PROGRAM)
    t.reg_write(R.R_PROG_N, 1)
    t.reg_write(R.R_CTRL, R.CTRL_LOAD)
    poll(t, R.ST_LOADING, 0, budget, 'LOAD complete')


def stop_safely(t, budget):
    """Record drain failure explicitly; never permit reuse after an unconfirmed stop."""
    t.reg_write(R.R_CTRL, 0)
    try:
        poll(t, R.ST_WR_IDLE, R.ST_WR_IDLE, budget, 'stop WR_IDLE', ignore_errors=True)
        return {'attempted': True, 'quiesced': True, 'error': None}
    except (RuntimeError, PollTimeout) as exc:
        t.quarantined = True
        return {'attempted': True, 'quiesced': False, 'error': str(exc)}


def audit_events(events, require_output=True):
    """Independently replay call ordering; final booleans alone are insufficient."""
    visible, quiet, halted, drained_after_halt, synced = False, False, False, False, False
    started, reads, stops = False, 0, 0
    for i, e in enumerate(events):
        check(e['seq'] == i, 'event sequence gap')
        op = e['op']
        if op == 'reg_read' and e['offset'] == R.R_STATUS:
            quiet = bool(e['value'] & R.ST_WR_IDLE)
            if started and e['value'] & R.ST_HALTED:
                halted = True
            if halted and quiet:
                drained_after_halt = True
        elif op == 'mem_write':
            check(quiet, 'memory write before observed WR_IDLE')
            visible = False
        elif op == 'sync_for_device':
            check(quiet, 'input sync before observed WR_IDLE')
            visible = True
        elif op == 'reg_write' and e['offset'] == R.R_CTRL:
            if e['value'] in (R.CTRL_LOAD, R.CTRL_RUN):
                check(visible and quiet, 'LOAD/RUN before input synchronization or quiet')
            if e['value'] == R.CTRL_RUN:
                started = True
                quiet = halted = drained_after_halt = synced = False
            elif e['value'] == 0:
                quiet = False  # must observe a NEW WR_IDLE before buffer reuse
                stops += 1
        elif op == 'sync_for_cpu':
            check(halted and drained_after_halt and quiet, 'CPU sync before HALTED then WR_IDLE')
            synced = True
        elif op == 'read_output':
            check(halted and drained_after_halt and quiet and synced, 'output read before ordered completion')
            reads += 1
    if require_output:
        check(started and reads == 1 and stops >= 1 and quiet, 'incomplete successful control flow')
    return True


def exercise(t, budget=8):
    check(type(budget) is int and 1 <= budget <= 1000, 'poll budget must be 1..1000')
    error, failure_status, actual = None, 'error', None
    try:
        prepare(t, budget)
        t.reg_write(R.R_CTRL, R.CTRL_CLEAR)
        t.reg_write(R.R_CTRL, R.CTRL_RUN)
        poll(t, R.ST_RUN, R.ST_RUN, budget, 'RUN accepted')
        poll(t, R.ST_HALTED, R.ST_HALTED, budget, 'HALTED')
        poll(t, R.ST_WR_IDLE, R.ST_WR_IDLE, budget, 'write completion')
        t.sync_for_cpu()
        actual = t.read_output()
        check(actual == EXPECTED, 'synthetic output mismatch')
    except (RuntimeError, PollTimeout) as exc:
        error = str(exc)
        failure_status = 'timeout' if isinstance(exc, PollTimeout) else 'error'
    cleanup = stop_safely(t, budget) if t.identified else {
        'attempted': False, 'quiesced': False, 'error': 'identity/profile unconfirmed; no control writes'}
    if not cleanup['quiesced'] and error is None:
        error, failure_status = cleanup['error'], 'timeout'
    try:
        audit_events(t.events, require_output=error is None)
        ordered = True
    except RuntimeError as exc:
        ordered = False
        error = error or str(exc)
    return {'passed': error is None and ordered and cleanup['quiesced'], 'error': error,
            'status': 'ok' if error is None else failure_status, 'ordering_audit': ordered,
            'cleanup': cleanup, 'actual_hex': actual.hex() if actual is not None else None,
            'expected_hex': EXPECTED.hex(), 'events': t.events}


def make_report(result, scenario):
    sources = ['boards/zcu102/selftest.py', 'boards/zcu102/README.md',
               'third_party/opentpu/opentpu/host/board.py', 'third_party/opentpu/opentpu/host/regs.py',
               'docs/observability-plan.md', 'tools/observability_report.py']
    return {'schema_version': 'observability-v1', 'evidence': 'synthetic', 'passed': result['passed'],
            'meaning': 'dry-run control-flow checks only; no board, ISA, RTL or model execution',
            'created_utc': datetime.now(timezone.utc).isoformat(),
            'condition': {
                'target': 'ZCU102-SKELETON-NO-BOARD', 'implementation_id': 'zcu102-dry-run-v1',
                'quantization': 'not-applicable-synthetic-bytes', 'cache_state': 'cold', 'clock_khz': None,
                'model': {'id': 'synthetic-byte-increment-NOT-Qwen', 'revision': 'fixture-v1',
                          'weights_sha256': hashlib.sha256(PAYLOAD).hexdigest()},
                'workload': {'prompt': 'synthetic memory selftest; NOT token inference',
                             'prompt_token_ids': [0], 'max_new_tokens': 1, 'sampling': 'greedy',
                             'batch_size': 1, 'context_capacity': 2, 'prefill_chunk': 1,
                             'kind': 'synthetic-memory-selftest', 'scenario': scenario},
                'architecture': {'kind': 'mock-register-profile', 'regmap': 5, 'hardware_verified': False},
                'environment': {'python': platform.python_version(), 'os': platform.platform()},
                'transport': {'kind': 'in-process-mock', 'sync_mode': 'separate-cpu-device-memory'}},
            'provenance': {
                'source_sha256': {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in sources},
                'bitstream_sha256': None, 'upstream_revision': 'd84db55712aba0d40811d7762cb052f05d55b7e5',
                'placeholder_notice': 'model hash is synthetic payload SHA256; token IDs are schema placeholders',
                'address_notice': 'mock offsets only; no ZCU102 physical mapping configured'},
            'samples': [{'request_id': 'dry-request-1', 'session_id': 'dry-session-1',
                         'status': result['status'], 'warmup': False, 'output_tokens': 0,
                         'timing': {'ttft_ms': None, 'prefill_host_ms': None,
                                    'decode_step_ms': None, 'inter_token_ms': None},
                         'pl_runs': None, 'experts': None, 'transfers': None}],
            'selftest': result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='required: mock only')
    parser.add_argument('--scenario', choices=SCENARIOS, default='normal')
    parser.add_argument('--poll-budget', type=int, default=8, help='synthetic poll count, NOT seconds')
    parser.add_argument('--output', type=Path, help='new directory only')
    args = parser.parse_args()
    if not args.dry_run:
        parser.error('real-board mode is not implemented; --dry-run is required (no hardware was accessed)')
    if not 1 <= args.poll_budget <= 1000:
        parser.error('--poll-budget must be 1..1000')
    out = args.output or ROOT / 'output/zcu102-selftest' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True, exist_ok=False)
    result = exercise(MockTransport(args.scenario), args.poll_budget)
    report = make_report(result, args.scenario)
    path = out / 'report.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    # Raw report is immutable after this point; validator records its exact input SHA256.
    validation = subprocess.run([sys.executable, str(ROOT / 'tools/observability_report.py'), str(path),
                                 '--output', str(out / 'validation')], capture_output=True, text=True, timeout=30)
    (out / 'validation.log').write_text(validation.stdout + validation.stderr, encoding='utf-8')
    passed = result['passed'] and validation.returncode == 0
    print(json.dumps({'passed': passed, 'report': str(path.resolve()),
                      'validation_exit_code': validation.returncode,
                      'validation_report': str((out / 'validation/report.json').resolve())}, ensure_ascii=False))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
