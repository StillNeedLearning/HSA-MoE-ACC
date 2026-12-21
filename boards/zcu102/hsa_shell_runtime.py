"""Standard-library host SDK for the HSA Shell ABI, not the legacy OpenTPU ABI.

Only DevMemTransport produces board evidence. No firmware loading, PS register
writes, automatic reset or model/ISA execution is performed by this module.
"""

from abc import ABC, abstractmethod
from contextlib import contextmanager
import argparse
import ctypes
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
import mmap
import os
from pathlib import Path
import platform
import re
import signal
import struct
import subprocess
import sys
import time
import unittest


CSR_BASE, DDR_BASE, DDR_SIZE = 0xA0000000, 0x20000000, 0x40000000
ID, ABI = 0x48534131, 0x00010000
CTRL, STATUS, PROG_ADDR, PROG_N, SNAP = 8, 12, 16, 20, 128
HALTED, ERROR, LOADING, WR_IDLE, AXI_ERR, CALIB, RUN = 1, 2, 4, 8, 16, 96, 128
PERF_NAMES = ('seq', 'dma', 'mxu', 'quant', 'vpu', 'tmem', 'actram', 'mem_frontend')
FENCE_CODE = struct.pack('<III', 0xd5033f9f, 0xd5033fdf, 0xd65f03c0)
STORE32_CODE = struct.pack('<III', 0xb9000001, 0xd5033f9f, 0xd65f03c0)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def uint32(value):
    if type(value) is not int or not 0 <= value <= 0xffffffff:
        raise ValueError('Unsigned 32-bit integer required')
    return value


def span(offset, length, capacity=DDR_SIZE, alignment=64):
    if (type(offset) is not int or type(length) is not int or offset < 0 or length <= 0 or
            offset % alignment or length % alignment or offset + length > capacity):
        raise ValueError('Invalid aligned DDR range')


def timeout(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError('Finite positive timeout required')
    return value


def pure_write32(store, mapping, offset, value):
    """Never use a ctypes scalar setter: it can read a write-only destination."""
    uint32(value)
    if type(offset) is not int or offset % 4 or not 0 <= offset <= len(mapping) - 4:
        raise ValueError('Invalid CSR offset')
    store(ctypes.addressof(ctypes.c_char.from_buffer(mapping)) + offset, value)


class ShellTransport(ABC):
    """Exclusive transport; CSR byte offsets, DDR offsets relative to DDR_BASE."""

    evidence = 'mock'
    capacity = DDR_SIZE

    @abstractmethod
    def platform_preflight(self):
        """Verify platform BEFORE any CSR access; return a stable device epoch."""

    @abstractmethod
    def read32(self, offset):
        pass

    @abstractmethod
    def write32(self, offset, value):
        pass

    @abstractmethod
    def read_mem(self, offset, length):
        pass

    @abstractmethod
    def write_mem(self, offset, data):
        pass

    @abstractmethod
    def barrier(self):
        pass

    @abstractmethod
    def idle_fence(self, timeout_s):
        """Try gated CLEAR: True proves ALL reads/writes idle; clears counters."""

    def reset(self):
        raise NotImplementedError('No CSR reset exists; operator must coordinate a real hardware reset')

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class AArch64Access:
    """The accepted fixed STR W1,[X0]; DSB SY; RET sequence, in sealed RX RAM."""

    def __init__(self):
        require(platform.machine().lower() in ('aarch64', 'arm64'), 'AArch64 is required')
        self.page = mmap.mmap(-1, mmap.PAGESIZE, prot=mmap.PROT_READ | mmap.PROT_WRITE)
        code = FENCE_CODE + STORE32_CODE
        self.page[:len(code)] = code
        address = ctypes.addressof(ctypes.c_char.from_buffer(self.page))
        clear = getattr(ctypes.CDLL('libgcc_s.so.1'), '__clear_cache')
        clear.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        clear.restype = None
        clear(address, address + len(code))
        libc = ctypes.CDLL(None, use_errno=True)
        libc.mprotect.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int)
        require(libc.mprotect(address, mmap.PAGESIZE, mmap.PROT_READ | mmap.PROT_EXEC) == 0,
                'Cannot seal MMIO access code RX')
        self.fence = ctypes.CFUNCTYPE(None)(address)
        self.store = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32)(address + len(FENCE_CODE))
        scratch = ctypes.c_uint32(0)
        self.store(ctypes.addressof(scratch), 0x12345678)
        require(scratch.value == 0x12345678, 'Pure STR startup test failed')


def validate_platform(info):
    require(info['ddr_base'] == DDR_BASE and info['ddr_size'] == DDR_SIZE and info['no_map'],
            'Exact non-reusable no-map DDR aperture required')
    require(abs(info['clock_hz'] - 100000000) <= 100000 and info['clock_enabled'], 'PL0 must run at 100 MHz')
    require(all(info[k] & 3 == 0 for k in ('hp0_rd', 'hp0_wr', 'hp1_rd', 'hp1_wr')),
            'Both HP AFI ports must use 128-bit width')
    require(info['hpm0_width'] & 0x300 == 0, 'HPM0 AFI must use 32-bit width')
    require(bool(info['epoch']), 'Device epoch is missing')


class DevMemTransport(ShellTransport):
    """Root-only, uncached /dev/mem; never loads firmware or changes PS/driver."""

    evidence = 'board'

    def __init__(self):
        require(platform.system() == 'Linux' and os.geteuid() == 0, 'Run in the board root terminal')
        import fcntl
        self.fd = None
        self.registers = self.memory = self.access = None
        self.closed = False
        self.fence_rejections = 0
        self.lock = open('/run/hsa-shell-bringup.lock', 'a')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.fd = os.open('/dev/mem', os.O_RDWR | os.O_SYNC)
            self.platform_preflight()
            self.access = AArch64Access()
            self.registers = mmap.mmap(self.fd, 4096, offset=CSR_BASE)
            self.memory = mmap.mmap(self.fd, DDR_SIZE, offset=DDR_BASE)
        except BaseException:
            self.close()
            raise

    def platform_preflight(self):
        require(not self.closed, 'Transport is closed')
        require(not Path('/dev/otpu_linux').exists() and not Path('/sys/module/linux_transport').exists(),
                'Legacy driver owns an incompatible ABI')
        require(Path('/sys/class/fpga_manager/fpga0/state').read_text().strip() == 'operating',
                'FPGA manager is not operating')
        node = Path('/sys/firmware/devicetree/base/reserved-memory/opentpu@20000000')
        require((node / 'reg').read_bytes() == struct.pack('>4I', 0, DDR_BASE, 0, DDR_SIZE),
                'DDR reservation does not match the Shell aperture')
        require((node / 'no-map').exists() and not (node / 'reusable').exists(), 'DDR must be no-map')
        ranges = re.findall(r'(?m)^\s*([0-9a-f]+)-([0-9a-f]+) : System RAM$', Path('/proc/iomem').read_text())
        require(bool(ranges) and any(int(b, 16) for _, b in ranges), 'Cannot prove RAM ownership')
        require(all(int(b, 16) < DDR_BASE or int(a, 16) >= DDR_BASE + DDR_SIZE for a, b in ranges),
                'Reserved aperture overlaps Linux RAM')
        words = [line.split() for line in Path('/sys/kernel/debug/clk/clk_summary').read_text().splitlines()]
        header = next((w for w in words if w and w[0] == 'clock' and 'rate' in w), None)
        row = next((w for w in words if w and w[0] == 'pl0_ref'), None)
        require(header is not None and row is not None, 'PL0 clock framework data missing')
        info = {'clock_hz': int(row[header.index('rate')]), 'ddr_base': DDR_BASE, 'ddr_size': DDR_SIZE,
                'no_map': True, 'epoch': Path('/proc/sys/kernel/random/boot_id').read_text().strip()}
        for name, addr in {'pl0_ref_ctrl': 0xff5e00c0, 'hp0_rd': 0xfd380000, 'hp0_wr': 0xfd380014,
                           'hp1_rd': 0xfd390000, 'hp1_wr': 0xfd390014, 'hpm0_width': 0xfd615000}.items():
            with mmap.mmap(self.fd, 4096, prot=mmap.PROT_READ, offset=addr & ~4095) as page:
                info[name] = struct.unpack_from('<I', page, addr & 4095)[0]
        info['clock_enabled'] = bool(info['pl0_ref_ctrl'] & (1 << 24))
        validate_platform(info)
        return info

    def barrier(self):
        require(not self.closed, 'Transport is closed')
        self.access.fence()

    def read32(self, offset):
        if type(offset) is not int or offset % 4 or not 0 <= offset < 4096 or offset == SNAP:
            raise ValueError('Invalid/read-forbidden CSR offset')
        self.barrier()
        value = ctypes.c_uint32.from_buffer(self.registers, offset).value
        self.barrier()
        return value

    def write32(self, offset, value):
        self.barrier()
        pure_write32(self.access.store, self.registers, offset, value)
        self.barrier()

    def read_mem(self, offset, length):
        span(offset, length)
        self.barrier()
        value = self.memory[offset:offset + length]
        self.barrier()
        return value

    def write_mem(self, offset, data):
        span(offset, len(data))
        self.barrier()
        self.memory[offset:offset + len(data)] = data
        self.barrier()

    def idle_fence(self, timeout_s):
        # CLEAR returns SLVERR until ALL reads/writes drain. Isolate that
        # expected rejection in a child: never install a Python SIGBUS handler.
        # Only this gated CLEAR probe is retryable; other faults quarantine.
        import resource
        timeout(timeout_s)
        pid = os.fork()
        if pid == 0:
            try:
                resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
                self.write32(CTRL, 4)
            except BaseException:
                os._exit(70)  # Never return into the caller's runtime in a fork child.
            os._exit(0)
        reaped = False
        deadline = time.monotonic() + timeout_s
        try:
            while True:
                done, status = os.waitpid(pid, os.WNOHANG)
                if done:
                    reaped = True
                    if os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0:
                        return True
                    if os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGBUS:
                        self.fence_rejections += 1
                        return False
                    raise OSError('Idle-fence child failed: ' + str(status))
                if time.monotonic() >= deadline:
                    raise TimeoutError('Idle-fence MMIO did not complete')
                time.sleep(.0001)
        finally:
            if not reaped:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def close(self):
        if not self.closed:
            for obj in (self.memory, self.registers):
                if obj is not None:
                    obj.close()
            if self.fd is not None:
                os.close(self.fd)
            self.lock.close()
            if self.access is not None:
                del self.access.store
                del self.access.fence
                self.access.page.close()
            self.closed = True


class MockShellTransport(ShellTransport):
    """Sparse DDR + scripted STATUS transitions. No simulated performance claim."""

    def __init__(self):
        self.regs = {0: ID, 4: ABI, STATUS: CALIB | HALTED | WR_IDLE, 0x40: 0x280, 0x44: 15,
                     PROG_ADDR: 0, PROG_N: 0, CTRL: 0, 0x20: 0}
        self.memory = {}
        self.events = []
        self.status_queue = []
        self.run_statuses = [CALIB | RUN, CALIB | RUN | HALTED, CALIB | RUN | HALTED | WR_IDLE]
        self.load_count = 0
        self.read_debt_polls = 0
        self.epoch = 'mock-reset-0'
        self.resets = 0
        self.closed = False
        self.run_perf = [[1, 11 + i, 1, 22 + i, 2, 33 + i, 3] for i in range(8)]
        self.live_perf = [row[:] for row in self.run_perf]
        self.snap_perf = [row[:] for row in self.live_perf]

    def platform_preflight(self):
        return {'ddr_base': DDR_BASE, 'ddr_size': DDR_SIZE, 'no_map': True, 'clock_hz': 99990000,
                'clock_enabled': True, 'hp0_rd': 0, 'hp0_wr': 0, 'hp1_rd': 0, 'hp1_wr': 0,
                'hpm0_width': 0x800, 'epoch': self.epoch}

    def barrier(self):
        self.events.append(('barrier',))

    def read32(self, offset):
        self.events.append(('read32', offset))
        if offset == SNAP:
            raise AssertionError('SNAP is write-only')
        if offset == STATUS and self.status_queue:
            self.regs[STATUS] = self.status_queue.pop(0)
        if offset == 0x100:
            self.snap_perf = [row[:] for row in self.live_perf]
            return self.live_perf[0][0]
        if 0x100 <= offset < 0x200:
            return self.snap_perf[(offset - 0x100) // 32][((offset - 0x100) % 32) // 4]
        return self.regs.get(offset, 0)

    def write32(self, offset, value):
        self.events.append(('write32', offset, value))
        if offset == SNAP:
            self.snap_perf = [row[:] for row in self.live_perf]
        elif offset == CTRL:
            if value == 0:
                self.regs[CTRL] = 0
                self.regs[STATUS] &= ~RUN
                self.status_queue = [s & ~RUN for s in self.status_queue]
            elif value == 1:
                require(self.regs.get(PROG_N, 0) > 0, 'No program descriptor')
                require(all(0x60 + 4 * i in self.regs for i in range(8)), 'Missing arguments')
                self.regs[CTRL] = 1
                self.live_perf = [row[:] for row in self.run_perf]
                self.status_queue = list(self.run_statuses)
            elif value == 4:
                self.live_perf = [[0] * 7 for _ in range(8)]
            elif value == 2:
                self.load_count += 1
                self.status_queue = [CALIB | HALTED | WR_IDLE | LOADING, CALIB | HALTED | WR_IDLE]
        else:
            self.regs[offset] = value

    def idle_fence(self, timeout_s):
        timeout(timeout_s)
        self.events.append(('idle_fence',))
        if self.regs[STATUS] & (ERROR | AXI_ERR | RUN | LOADING):
            return False
        if self.read_debt_polls:
            self.read_debt_polls -= 1
            return False
        self.write32(CTRL, 4)
        return True

    def read_mem(self, offset, length):
        self.events.append(('read_mem', offset, length))
        return bytes(self.memory.get(offset + i, 0) for i in range(length))

    def write_mem(self, offset, data):
        self.events.append(('write_mem', offset, len(data)))
        self.memory.update((offset + i, value) for i, value in enumerate(data))

    def reset(self):
        self.resets += 1
        memory, events = self.memory, self.events
        resets = self.resets
        self.__init__()
        self.resets = resets
        self.memory, self.events = memory, events
        self.epoch = 'mock-reset-' + str(resets)

    def close(self):
        self.closed = True


class HSAShellRuntime:
    """One owner, one known build, fail-closed session and resident IMEM identity."""

    def __init__(self, transport, max_instructions=4096, hp_count=2, power_module=None, poll_s=.001):
        if type(max_instructions) is not int or not 1 <= max_instructions <= 4096:
            raise ValueError('Verified ICACHE=0 build supports at most 4096 instructions')
        if hp_count not in (1, 2) or type(hp_count) is not int:
            raise ValueError('Expected HP count must be 1 or 2')
        timeout(poll_s)
        self.transport = transport
        self.max_instructions = max_instructions
        self.hp_count = hp_count
        self.poll_s = poll_s
        self.power_module = power_module
        self._quarantined = False
        self._closed = False
        self._identity_verified = False
        self._ready = False
        self._drained = False
        self._loaded = None
        self._args_set = False
        self.info = None
        self.last_failure = None

    @property
    def quarantined(self):
        return self._quarantined

    def _usable(self):
        require(not self._closed, 'Runtime is closed')
        require(not self.quarantined, 'Session quarantined; coordinated reset and preflight required')
        require(self._ready, 'Call preflight first')

    def _status(self):
        status = self.transport.read32(STATUS)
        require(not status & (ERROR | AXI_ERR), 'Sticky ERROR/AXI_ERR: ' + hex(status))
        require(status & CALIB == CALIB, 'Calibration/reset generation lost')
        return status

    def _wait(self, predicate, timeout_s):
        deadline = time.monotonic() + timeout(timeout_s)
        while True:
            status = self._status()
            if predicate(status):
                return status
            if time.monotonic() >= deadline:
                raise TimeoutError('Shell completion/drain timeout')
            time.sleep(min(self.poll_s, max(0, deadline - time.monotonic())))

    @contextmanager
    def _operation(self):
        try:
            yield
        except BaseException as exc:
            self._quarantined = True
            self._drained = False
            self._loaded = None
            self.last_failure = {'error': repr(exc), 'stop_error': None}
            try:
                if self._identity_verified:
                    self.transport.write32(CTRL, 0)
                    self.transport.barrier()
                    deadline = time.monotonic() + .05
                    while True:
                        status = self.transport.read32(STATUS)
                        self.last_failure['stop_status'] = status
                        self.last_failure['write_drain_observed'] = bool(status & WR_IDLE)
                        if status & WR_IDLE or time.monotonic() >= deadline:
                            break
                        time.sleep(self.poll_s)
            except Exception as stop_error:
                self.last_failure['stop_error'] = repr(stop_error)
            raise

    def preflight(self):
        require(not self._closed, 'Runtime is closed')
        require(not self.quarantined, 'Cannot clear quarantine using preflight')
        self._identity_verified = False
        with self._operation():
            info = self.transport.platform_preflight()
            validate_platform(info)
            identity = {name: self.transport.read32(off) for name, off in
                        (('id', 0), ('abi', 4), ('geometry', 0x40), ('capabilities', 0x44))}
            require(identity['id'] == ID and identity['abi'] == ABI, 'Unknown Shell ID/ABI')
            require(identity['geometry'] == (self.hp_count << 8 | 128), 'Geometry mismatch')
            require(identity['capabilities'] & 15 == 15, 'Required common-clock/mask/ARG/SNAP capability absent')
            self._identity_verified = True
            self._status()
            if self.info is not None and info['epoch'] != self.info['epoch']:
                self._loaded = None
                self._args_set = False
            self.info = dict(info, **identity, evidence=self.transport.evidence,
                             hp_count=self.hp_count, hp_bits=128)
            self._ready = True
            self._drained = False
        self.stop_and_drain()
        self.info['status'] = self._status()
        return dict(self.info)

    def stop_and_drain(self, timeout_s=5.0):
        self._usable()
        timeout(timeout_s)
        with self._operation():
            self._drained = False
            self.transport.write32(CTRL, 0)
            deadline = time.monotonic() + timeout_s
            self._wait(lambda s: s & (HALTED | WR_IDLE) == HALTED | WR_IDLE and not s & (RUN | LOADING),
                       max(.000001, deadline - time.monotonic()))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('All-idle fence timeout; buffers remain quarantined')
                if self.transport.idle_fence(remaining):
                    break
                self._status()
                time.sleep(min(self.poll_s, remaining))
            self._status()
            self.transport.barrier()
            self._drained = True

    def _idle(self):
        self._usable()
        status = self._status()
        require(status & (HALTED | WR_IDLE) == HALTED | WR_IDLE and not status & (RUN | LOADING),
                'Shell is not stopped and write-idle')
        require(self._drained, 'Call stop_and_drain before DDR/argument access')
        require(self.transport.read32(CTRL) == 0, 'Shell is still running')
        if self._loaded is not None:
            require(self.transport.read32(PROG_ADDR) == self._loaded['offset'] and
                    self.transport.read32(PROG_N) == self._loaded['insn_count'],
                    'Resident descriptor lost; reset or competing owner detected')

    def write_ddr(self, offset, data, verify_sha=True):
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise ValueError('Bytes-like DDR payload required')
        data = bytes(data)
        span(offset, len(data), self.transport.capacity)
        if type(verify_sha) is not bool:
            raise ValueError('verify_sha must be bool')
        self._usable()
        with self._operation():
            self._idle()
            if self._loaded and offset < self._loaded['offset'] + self._loaded['padded_bytes'] and (
                    self._loaded['offset'] < offset + len(data)):
                self._loaded = None
            self.transport.barrier()
            self.transport.write_mem(offset, data)
            self.transport.barrier()
            digest = hashlib.sha256(data).hexdigest()
            if verify_sha:
                require(hashlib.sha256(self.transport.read_mem(offset, len(data))).hexdigest() == digest,
                        'DDR SHA256 readback mismatch')
            return digest

    def read_ddr(self, offset, length):
        span(offset, length, self.transport.capacity)
        self._usable()
        with self._operation():
            self._idle()
            self.transport.barrier()
            data = self.transport.read_mem(offset, length)
            require(len(data) == length, 'Short DDR read')
            self.transport.barrier()
            return data

    def load_program(self, ddr_offset, program_bytes, insn_count):
        if not isinstance(program_bytes, (bytes, bytearray, memoryview)):
            raise ValueError('Program must be bytes-like')
        data = bytes(program_bytes)
        if type(insn_count) is not int or not 1 <= insn_count <= self.max_instructions:
            raise ValueError('Instruction count exceeds the verified IMEM capacity')
        if len(data) != insn_count * 32:
            raise ValueError('Exactly 32 bytes per instruction required; no implicit truncation')
        padded = data + bytes((-len(data)) % 128)
        span(ddr_offset, len(padded), self.transport.capacity, 128)
        self._usable()
        with self._operation():
            self._idle()
            identity = {'offset': ddr_offset, 'insn_count': insn_count, 'padded_bytes': len(padded),
                        'sha256': hashlib.sha256(padded).hexdigest(), 'epoch': self.info['epoch']}
            if identity == self._loaded:
                require(self.transport.read32(PROG_ADDR) == ddr_offset and
                        self.transport.read32(PROG_N) == insn_count, 'Resident descriptor changed')
                require(hashlib.sha256(self.read_ddr(ddr_offset, len(padded))).hexdigest() == identity['sha256'],
                        'Resident program DDR changed')
                return dict(identity, reused=True)
            self._args_set = False
            self.write_ddr(ddr_offset, padded)
            self.transport.write32(PROG_ADDR, ddr_offset)
            self.transport.write32(PROG_N, insn_count)
            require(self.transport.read32(PROG_ADDR) == ddr_offset and self.transport.read32(PROG_N) == insn_count,
                    'Program descriptor readback mismatch')
            self._drained = False
            self.transport.write32(CTRL, 2)
            self._wait(lambda s: not s & (LOADING | RUN), 5.0)
            self.stop_and_drain()
            self._loaded = identity
            return dict(identity, reused=False)

    def set_args(self, args_8):
        if not isinstance(args_8, (list, tuple)) or len(args_8) != 8:
            raise ValueError('Exactly eight ARG values required')
        values = [uint32(v) for v in args_8]
        self._usable()
        with self._operation():
            self._idle()
            self._args_set = False
            for i, value in enumerate(values):
                self.transport.write32(0x60 + 4 * i, value)
                require(self.transport.read32(0x60 + 4 * i) == value, 'ARG readback mismatch')
            self.transport.barrier()
            self._args_set = True

    def snapshot(self):
        self._usable()
        with self._operation():
            status = self._status()
            require(status & (HALTED | WR_IDLE) == HALTED | WR_IDLE and not status & LOADING,
                    'Snapshot requires completed or idle core')
            self.transport.write32(SNAP, 1)
            self.transport.barrier()
            records = [[None if i == 0 and j == 0 else self.transport.read32(0x100 + i * 32 + j * 4)
                        for j in range(7)] for i in range(8)]
            records[0][0] = self.transport.read32(0x100)
            return {name: {'valid': bool(w[0] & 1), 'busy_cycles': w[1] | w[2] << 32,
                           'stall_cycles': w[3] | w[4] << 32, 'commits': w[5] | w[6] << 32}
                    for name, w in zip(PERF_NAMES, records)}

    def _power_start(self):
        if self.power_module is None or self.transport.evidence != 'board':
            return None, 'Power hook absent or transport is not board evidence'
        try:
            inventory = self.power_module.probe()
            return self.power_module.PowerSampler(inventory, interval=.1).start(), None
        except Exception as exc:
            return None, repr(exc)

    def run(self, clear_counters=True, timeout_s=5.0, snapshot=True):
        timeout(timeout_s)
        if type(clear_counters) is not bool or type(snapshot) is not bool:
            raise ValueError('clear_counters and snapshot must be bool')
        self._usable()
        sampler = None
        with self._operation():
            self._idle()
            require(self._loaded is not None and self._args_set, 'Load a program and set all eight arguments first')
            result = {'evidence': self.transport.evidence, 'power': None, 'perf': None,
                      'device_ms': None, 'scope': 'Shell lifecycle, not model inference throughput'}
            sampler, result['power_reason'] = self._power_start()
            started = time.monotonic_ns()
            self._drained = False
            try:
                if clear_counters:
                    self.transport.write32(CTRL, 4)
                self.transport.write32(CTRL, 1)
                result['status'] = self._wait(lambda s: s & (RUN | HALTED | WR_IDLE) == RUN | HALTED | WR_IDLE
                                              and not s & LOADING, timeout_s)
                if snapshot:
                    result['perf'] = self.snapshot()
                result['icount'] = self.transport.read32(0x20)
            finally:
                result['host_ms'] = (time.monotonic_ns() - started) / 1e6
                if sampler is not None:
                    try:
                        result['power'] = sampler.stop()
                    except Exception as exc:
                        result['power_reason'] = repr(exc)
            # Stop the power thread BEFORE the optional fork-based idle fence.
            self.stop_and_drain(timeout_s)
            result['post_stop_status'] = self._status()
            result['drain_clears_counters'] = True
            result['resident_program'] = dict(self._loaded)
            result['power_scope'] = 'VCCINT + VCCBRAM + VCCAUX, not whole-board power'
            return result

    def recover_after_reset(self):
        """Mock supports reset; real transport requires an external reset owner."""
        require(self.quarantined, 'Recovery is only for a quarantined session')
        self.transport.reset()  # DevMemTransport deliberately has no automatic reset.
        self._loaded = None
        self._args_set = self._ready = self._drained = False
        self._quarantined = False
        return self.preflight()

    def close(self):
        if self._closed:
            return
        try:
            if self._ready and not self.quarantined:
                self.stop_and_drain()
        finally:
            self._ready = False
            self._closed = True
            self.transport.close()

    def __enter__(self):
        try:
            self.preflight()
        except BaseException:
            self._closed = True
            self.transport.close()
            raise
        return self

    def __exit__(self, *exc):
        self.close()


def board_smoke(out, power_path=None):
    report = {'schema': 'hsa-shell-runtime-smoke-v1', 'evidence': 'board', 'passed': False,
              'scope': 'Dedicated bringup Shell/BIST only; no hsa_core or ISA execution',
              'source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    try:
        report['git'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True,
                                                stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        report['git'] = None
    runtime = None
    try:
        module = None
        if power_path:
            try:
                spec = importlib.util.spec_from_file_location('runtime_power', power_path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            except Exception as exc:
                report['power_hook_error'] = repr(exc)
                module = None
        runtime = HSAShellRuntime(DevMemTransport(), power_module=module)
        report['preflight'] = runtime.preflight()
        program = runtime.load_program(0, bytes(32), 1)
        report['program'] = program
        report['reuse'] = runtime.load_program(0, bytes(32), 1)
        source = {ch: bytes((i + ch * 31) & 255 for i in range(64)) for ch in (0, 1)}
        for ch in (0, 1):
            runtime.write_ddr(ch * (DDR_SIZE // 2) + 1024 * 64, source[ch])
            runtime.write_ddr(ch * (DDR_SIZE // 2) + 2048 * 64, bytes(64))
        report['args'] = [1024, 2048, 3, 1, 0, 0, 0, 0]
        runtime.set_args(report['args'])
        report['run'] = runtime.run()
        report['ddr_checks'] = []
        for ch in (0, 1):
            expected = bytes(value ^ 0xa5 ^ ch ^ i for i, value in enumerate(source[ch]))
            data = runtime.read_ddr(ch * (DDR_SIZE // 2) + 2048 * 64, 64)
            require(data == expected, 'HP' + str(ch) + ' smoke data mismatch')
            report['ddr_checks'].append({'channel': ch, 'bytes': len(data), 'passed': True,
                                         'actual_hex': data.hex(), 'expected_hex': expected.hex()})
        require(report['run']['perf']['seq']['commits'] == 1 and report['run']['perf']['dma']['commits'] == 2,
                'Smoke completion counters mismatch')
        report['both_hp_verified'] = True
        report['passed'] = True
    except Exception as exc:
        report['error'] = repr(exc)
    finally:
        if runtime is not None:
            report['idle_fence_rejections'] = runtime.transport.fence_rejections
            report['last_failure'] = runtime.last_failure
            try:
                runtime.close()
            except Exception as exc:
                report['passed'] = False
                report['close_error'] = repr(exc)
            report['quarantined'] = runtime.quarantined
        (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


class RuntimeSelfTests(unittest.TestCase):
    def setUp(self):
        self.transport = MockShellTransport()
        self.runtime = HSAShellRuntime(self.transport, poll_s=.0001)
        self.runtime.preflight()

    def test_resident_program_and_run(self):
        self.assertFalse(self.runtime.load_program(128, bytes(32), 1)['reused'])
        self.assertTrue(self.runtime.load_program(128, bytes(32), 1)['reused'])
        self.assertEqual(self.transport.load_count, 1)
        self.runtime.set_args([0] * 8)
        result = self.runtime.run()
        self.assertEqual(result['evidence'], 'mock')
        self.assertEqual(len(result['perf']), 8)
        self.assertIsNone(result['power'])
        self.assertFalse(self.runtime.quarantined)

    def test_no_snap_read(self):
        self.runtime.snapshot()
        self.assertNotIn(('read32', SNAP), self.transport.events)
        self.assertEqual([e for e in self.transport.events if e[0] == 'read32'][-1], ('read32', 0x100))

    def test_alignment(self):
        with self.assertRaises(ValueError):
            self.runtime.load_program(64, bytes(32), 1)
        with self.assertRaises(ValueError):
            self.runtime.write_ddr(1, bytes(64))

    def test_quarantine(self):
        self.transport.regs[STATUS] |= AXI_ERR
        with self.assertRaises(RuntimeError):
            self.runtime.stop_and_drain()
        self.assertTrue(self.runtime.quarantined)
        with self.assertRaises(RuntimeError):
            self.runtime.read_ddr(0, 64)
        self.runtime.recover_after_reset()
        self.assertFalse(self.runtime.quarantined)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--self-test', action='store_true')
    group.add_argument('--board-smoke', action='store_true')
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--power-monitor', type=Path)
    args = parser.parse_args(argv)
    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(RuntimeSelfTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out = args.output_dir or Path('output') / ('hsa-runtime-smoke-' + stamp)
    out.mkdir(parents=True, exist_ok=False)
    report = board_smoke(out, args.power_monitor)
    print(json.dumps({'passed': report['passed'], 'report': str(out / 'report.json')}))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
