"""Offline lifecycle regressions; all simulated values are mock evidence."""

import ctypes
import importlib.util
from pathlib import Path
import struct
from unittest.mock import patch

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('runtime_sdk', ROOT / 'boards/zcu102/hsa_shell_runtime.py')
sdk = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sdk)


@pytest.fixture
def ready():
    transport = sdk.MockShellTransport()
    runtime = sdk.HSAShellRuntime(transport, poll_s=.0001)
    runtime.preflight()
    return runtime, transport


def prepared(ready):
    runtime, transport = ready
    runtime.load_program(128, bytes(32), 1)
    runtime.set_args([0] * 8)
    return runtime, transport


def test_pure_store_never_reads_or_modifies_in_python():
    page = bytearray(4096)
    calls = []
    sdk.pure_write32(lambda address, value: calls.append((address, value)), page, sdk.SNAP, 1)
    assert calls == [(ctypes.addressof(ctypes.c_char.from_buffer(page)) + sdk.SNAP, 1)]
    assert page == bytearray(4096)
    assert struct.unpack('<III', sdk.STORE32_CODE) == (0xb9000001, 0xd5033f9f, 0xd65f03c0)


@pytest.mark.parametrize('offset,value', [(-4, 1), (1, 1), (4096, 1), (0, -1), (0, 2**32), (True, 0)])
def test_bad_store_cannot_reach_hardware(offset, value):
    with pytest.raises(ValueError):
        sdk.pure_write32(lambda *a: pytest.fail('Store invoked'), bytearray(4096), offset, value)


def test_snapshot_order_and_64bit_decode(ready):
    runtime, transport = ready
    transport.live_perf = [row[:] for row in transport.run_perf]
    perf = runtime.snapshot()
    assert list(perf) == list(sdk.PERF_NAMES)
    for i, name in enumerate(sdk.PERF_NAMES):
        assert perf[name] == {'valid': True, 'busy_cycles': (1 << 32) + 11 + i,
                              'stall_cycles': (2 << 32) + 22 + i, 'commits': (3 << 32) + 33 + i}
    events = transport.events
    start = events.index(('write32', sdk.SNAP, 1))
    reads = [e[1] for e in events[start:] if e[0] == 'read32']
    assert len(reads) == 56 and reads[-1] == 0x100
    assert sdk.SNAP not in reads


@pytest.mark.parametrize('reg,value', [(0, 0), (4, 2), (0x40, 0x240), (0x40, 0x180), (0x44, 7)])
def test_preflight_identity_no_unsafe_stop(reg, value):
    transport = sdk.MockShellTransport()
    transport.regs[reg] = value
    runtime = sdk.HSAShellRuntime(transport)
    with pytest.raises(RuntimeError):
        runtime.preflight()
    assert runtime.quarantined
    assert not any(e[0] == 'write32' for e in transport.events)


def test_profile_b_geometry():
    transport = sdk.MockShellTransport()
    transport.regs[0x40] = 0x180
    assert sdk.HSAShellRuntime(transport, hp_count=1).preflight()['geometry'] == 0x180


@pytest.mark.parametrize('field,value', [('no_map', False), ('ddr_size', 64), ('clock_hz', 0),
                                         ('clock_enabled', False), ('hp0_rd', 1), ('hp1_wr', 2),
                                         ('hpm0_width', 0x100), ('epoch', '')])
def test_platform_failure_before_any_csr(field, value):
    transport = sdk.MockShellTransport()
    info = transport.platform_preflight()
    info[field] = value
    transport.platform_preflight = lambda: info
    with pytest.raises(RuntimeError):
        sdk.HSAShellRuntime(transport).preflight()
    assert not transport.events


@pytest.mark.parametrize('offset,data,count', [(64, bytes(32), 1), (-128, bytes(32), 1),
                                               (sdk.DDR_SIZE, bytes(32), 1), (0, bytes(32), 0),
                                               (0, bytes(32), 4097), (0, bytes(31), 1),
                                               (0, bytes(64), 1), (0, bytes(32), True)])
def test_program_validation_before_device_access(ready, offset, data, count):
    runtime, transport = ready
    events = len(transport.events)
    with pytest.raises(ValueError):
        runtime.load_program(offset, data, count)
    assert len(transport.events) == events
    assert not runtime.quarantined


def test_program_padding_readback_and_reuse(ready):
    runtime, transport = ready
    program = bytes(range(32))
    first = runtime.load_program(128, program, 1)
    assert first['padded_bytes'] == 128 and not first['reused']
    assert runtime.read_ddr(128, 128) == program + bytes(96)
    assert runtime.load_program(128, program, 1)['reused']
    assert transport.load_count == 1
    runtime.set_args([1] * 8)
    runtime.run()
    assert runtime.load_program(128, program, 1)['reused']
    assert transport.load_count == 1


def test_maximum_capacity_program(ready):
    runtime, _ = ready
    assert runtime.load_program(0, bytes(4096 * 32), 4096)['insn_count'] == 4096


def test_program_overlap_invalidates_residency(ready):
    runtime, transport = ready
    runtime.load_program(128, bytes(32), 1)
    runtime.write_ddr(192, bytes([1]) * 64)
    assert not runtime.load_program(128, bytes(32), 1)['reused']
    assert transport.load_count == 2


def test_nonoverlapping_write_keeps_residency(ready):
    runtime, transport = ready
    runtime.load_program(128, bytes(32), 1)
    runtime.write_ddr(256, bytes(64))
    assert runtime.load_program(128, bytes(32), 1)['reused']
    assert transport.load_count == 1


def test_outside_owner_program_corruption_quarantines(ready):
    runtime, transport = ready
    runtime.load_program(128, bytes(32), 1)
    transport.memory[128] = 1
    with pytest.raises(RuntimeError, match='Resident program DDR changed'):
        runtime.load_program(128, bytes(32), 1)
    assert runtime.quarantined


@pytest.mark.parametrize('reg', [sdk.PROG_ADDR, sdk.PROG_N])
def test_reset_or_descriptor_change_detected(ready, reg):
    runtime, transport = prepared(ready)
    transport.regs[reg] = 0
    with pytest.raises(RuntimeError, match='descriptor lost'):
        runtime.run()
    assert runtime.quarantined
    assert ('write32', sdk.CTRL, 1) not in transport.events


def test_ddr_corruption_during_write_quarantines(ready):
    runtime, transport = ready
    original = transport.read_mem
    transport.read_mem = lambda off, length: bytes([1]) + original(off, length)[1:]
    with pytest.raises(RuntimeError, match='SHA256'):
        runtime.write_ddr(0, bytes(64))
    assert runtime.quarantined


@pytest.mark.parametrize(
    'offset,length',
    [(-64, 64), (1, 64), (0, 0), (0, 32), (sdk.DDR_SIZE - 64, 128), (True, 64)],
)
def test_ddr_range_rejected(ready, offset, length):
    runtime, transport = ready
    events = len(transport.events)
    with pytest.raises(ValueError):
        runtime.read_ddr(offset, length)
    assert len(transport.events) == events


def test_ddr_last_line_and_barriers(ready):
    runtime, transport = ready
    runtime.write_ddr(sdk.DDR_SIZE - 64, bytes(range(64)))
    assert runtime.read_ddr(sdk.DDR_SIZE - 64, 64) == bytes(range(64))
    assert transport.events[-1] == ('barrier',)


@pytest.mark.parametrize('args', [[], [0] * 7, [0] * 9, [True] * 8, [-1] * 8, [2**32] * 8])
def test_arg_validation(ready, args):
    runtime, transport = ready
    count = len(transport.events)
    with pytest.raises(ValueError):
        runtime.set_args(args)
    assert len(transport.events) == count


def test_arg0_through_arg7_readback(ready):
    runtime, transport = ready
    values = [i * 0x01010101 for i in range(8)]
    runtime.set_args(values)
    assert [transport.regs[0x60 + 4 * i] for i in range(8)] == values


def test_halted_without_write_idle_must_continue_waiting(ready):
    runtime, transport = prepared(ready)
    transport.run_statuses = [sdk.CALIB | sdk.RUN | sdk.HALTED] * 5 + [0xe9]
    result = runtime.run()
    assert result['status'] == 0xe9
    run_event = transport.events.index(('write32', sdk.CTRL, 1))
    snap_event = transport.events.index(('write32', sdk.SNAP, 1))
    assert transport.events[run_event:snap_event].count(('read32', sdk.STATUS)) >= 6


def test_all_idle_fence_waits_old_reads(ready):
    runtime, transport = ready
    transport.read_debt_polls = 3
    count = transport.events.count(('idle_fence',))
    runtime.stop_and_drain()
    assert transport.events.count(('idle_fence',)) - count == 4
    assert not runtime.quarantined


@pytest.mark.parametrize('flag', [sdk.ERROR, sdk.AXI_ERR, sdk.ERROR | sdk.AXI_ERR])
def test_sticky_fault_quarantine_and_refusal(ready, flag):
    runtime, transport = prepared(ready)
    transport.run_statuses = [0xe9 | flag]
    with pytest.raises(RuntimeError, match='Sticky'):
        runtime.run()
    assert runtime.quarantined
    assert transport.regs[sdk.STATUS] & flag == flag
    for operation in [lambda: runtime.read_ddr(0, 64), lambda: runtime.write_ddr(0, bytes(64)),
                      lambda: runtime.load_program(0, bytes(32), 1), lambda: runtime.set_args([0] * 8),
                      runtime.preflight, runtime.run]:
        events = len(transport.events)
        with pytest.raises(RuntimeError, match='quarantin'):
            operation()
        assert len(transport.events) == events


def test_timeout_stop_and_explicit_recovery(ready):
    runtime, transport = prepared(ready)
    transport.run_statuses = [sdk.CALIB | sdk.RUN]
    with pytest.raises(TimeoutError):
        runtime.run(timeout_s=.003)
    assert runtime.quarantined and transport.regs[sdk.CTRL] == 0
    assert runtime.last_failure is not None
    runtime.recover_after_reset()
    assert not runtime.quarantined
    with pytest.raises(RuntimeError, match='Load a program'):
        runtime.run()


def test_unending_old_reads_timeout(ready):
    runtime, transport = ready
    transport.read_debt_polls = 100000
    with pytest.raises(TimeoutError):
        runtime.stop_and_drain(timeout_s=.002)
    assert runtime.quarantined


@pytest.mark.parametrize('value', [0, -1, float('inf'), float('nan'), True, '1'])
def test_bad_timeout_does_not_start(ready, value):
    runtime, transport = prepared(ready)
    events = len(transport.events)
    with pytest.raises(ValueError):
        runtime.run(timeout_s=value)
    assert len(transport.events) == events


def test_optional_snapshot_and_power_none(ready):
    runtime, transport = prepared(ready)
    result = runtime.run(snapshot=False, clear_counters=False)
    assert result['perf'] is None and result['power'] is None and result['device_ms'] is None
    assert result['evidence'] == 'mock' and 'absent' in result['power_reason']
    assert ('write32', sdk.SNAP, 1) not in transport.events
    assert result['drain_clears_counters']


def test_power_module_not_started_for_mock(ready):
    runtime, _ = prepared(ready)

    class NoPower:
        def probe(self):
            pytest.fail('Mock must not collect board power')
    runtime.power_module = NoPower()
    assert runtime.run()['power'] is None


def test_unavailable_optional_power_is_none():
    transport = sdk.MockShellTransport()
    transport.evidence = 'board'  # Fake transport only for exercising the hook, no report is written.
    runtime = sdk.HSAShellRuntime(transport)
    runtime.preflight()

    class Unavailable:
        def probe(self):
            raise OSError('No sensors')
    runtime.power_module = Unavailable()
    sampler, reason = runtime._power_start()
    assert sampler is None and 'No sensors' in reason


def test_preflight_required():
    runtime = sdk.HSAShellRuntime(sdk.MockShellTransport())
    with pytest.raises(RuntimeError, match='preflight'):
        runtime.write_ddr(0, bytes(64))


def test_close_releases_transport(ready):
    runtime, transport = ready
    runtime.close()
    assert transport.closed


def test_self_test_entry_point():
    assert sdk.main(['--self-test']) == 0


def test_smoke_report_git_unavailable(tmp_path):
    with patch.object(sdk.subprocess, 'check_output', side_effect=FileNotFoundError('git')):
        with patch.object(sdk, 'DevMemTransport', side_effect=OSError('No board')):
            result = sdk.board_smoke(tmp_path)
    assert result['git'] is None and not result['passed']
    assert (tmp_path / 'report.json').is_file()


def test_closed_runtime_rejects_reuse(ready):
    runtime, transport = ready
    runtime.close()
    runtime.close()
    with pytest.raises(RuntimeError, match='closed'):
        runtime.preflight()
    with pytest.raises(RuntimeError, match='closed'):
        runtime.read_ddr(0, 64)


def test_snapshot_refuses_busy_core(ready):
    runtime, transport = ready
    transport.regs[sdk.STATUS] = sdk.CALIB | sdk.RUN
    with pytest.raises(RuntimeError, match='Snapshot requires'):
        runtime.snapshot()
    assert ('write32', sdk.SNAP, 1) not in transport.events


def test_repeated_preflight_unknown_device_does_not_write(ready):
    runtime, transport = ready
    transport.regs[0] = 0
    start = len(transport.events)
    with pytest.raises(RuntimeError):
        runtime.preflight()
    assert not any(e[0] == 'write32' for e in transport.events[start:])


def test_new_program_requires_fresh_args(ready):
    runtime, _ = prepared(ready)
    runtime.load_program(256, bytes([1]) * 32, 1)
    with pytest.raises(RuntimeError, match='set all eight'):
        runtime.run()


def test_missing_calibration_quarantines(ready):
    runtime, transport = ready
    transport.regs[sdk.STATUS] &= ~sdk.CALIB
    with pytest.raises(RuntimeError, match='Calibration'):
        runtime.stop_and_drain()
    assert runtime.quarantined


def test_argument_readback_failure_quarantines(ready):
    runtime, transport = ready
    original = transport.read32
    transport.read32 = lambda off: 99 if off == 0x70 else original(off)
    with pytest.raises(RuntimeError, match='ARG readback'):
        runtime.set_args([0] * 8)
    assert runtime.quarantined


def test_failed_context_entry_releases_transport():
    transport = sdk.MockShellTransport()
    transport.regs[0] = 0
    with pytest.raises(RuntimeError):
        with sdk.HSAShellRuntime(transport):
            pytest.fail('Invalid device entered context')
    assert transport.closed


def test_keyboard_interrupt_stops_and_quarantines(ready):
    runtime, transport = prepared(ready)
    original = transport.read32

    def interrupt_after_start(offset):
        if offset == sdk.STATUS and transport.regs[sdk.CTRL] == 1:
            raise KeyboardInterrupt()
        return original(offset)

    transport.read32 = interrupt_after_start
    with pytest.raises(KeyboardInterrupt):
        runtime.run()
    assert runtime.quarantined and transport.regs[sdk.CTRL] == 0
