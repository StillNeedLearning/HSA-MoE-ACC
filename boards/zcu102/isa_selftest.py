"""Step 8.3b-2: tiny ISA golden images, matched OCM FSBL, and halted-CPU JTAG tests.

--prepare-only does not connect to hardware. --execute requires explicit cold JTAG boot.
All generated files go outside the repository. No Linux DMA and no model inference.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import time

sys.dont_write_bytecode = True
import board_bringup as B

ROOT = B.ROOT
sys.path.insert(0, str(B.UPSTREAM))
import numpy as np
from opentpu import isa as I, target
from opentpu.isasim import Machine

BUILD = Path('D:/workspace/moe_lab/output/zcu102-d128-system/20261126T132712047334Z')
PATCH = Path('D:/workspace/moe_lab/output/zcu102-vendor-patch/20261126T115311/mirror-72113-files.zip')
BIT_SHA = '99d974297a306b5f3b242d299e82c57ca75c2b8e183662df95044fd7502adebc'
CONFIG = ROOT/'configs/zcu102-qwen3-d128.toml'
BASE = Path('D:/workspace/moe_lab/output/zcu102-isa-selftest')
NAMES = ('isa_selftest.py', 'isa_selftest.tcl', 'isa-selftest.md')
IMAGE_BYTES, PROGRAM_AT, OUTPUT_AT = 16384, 12288, 8192


def external(path):
    path = path.resolve()
    if path == ROOT or ROOT in path.parents or not str(path).isascii():
        raise ValueError('Output must be outside Git in a pure ASCII directory')
    return path


def inputs(cfg):
    """Small exact finite operands; copy includes channel crossing and a masked tail."""
    x = (np.arange(128, dtype=np.float32) - 64) / 8
    image = np.zeros(IMAGE_BYTES, np.uint8)
    image[:x.nbytes] = x.view(np.uint8)
    yield 'copy', image.copy(), [I.ld(0, 0, 35), I.st(OUTPUT_AT+4, 0, 35), I.halt()], OUTPUT_AT+4, 35
    image[1024:1536] = (x[::-1].copy() / 2).view(np.uint8)
    yield 'vadd', image.copy(), [I.ld(0, 0, 128), I.ld(1024, 256, 128),
        I.vop(I.V_ADD, 512, 0, 256, 1, 128, 128, 128, 128),
        I.st(OUTPUT_AT, 512, 128), I.halt()], OUTPUT_AT, 128
    # Two ACT rows, two K blocks and five output columns exercise replay/tails.
    x2 = ((np.arange(512).reshape(2, 256) % 29) - 14).astype(np.float32) / 16
    weights = ((np.arange(1280).reshape(5, 256) % 17) - 8).astype(np.int8)
    scales = np.zeros((5, 8), np.uint8)
    scales[:, :4] = np.array([.25, .5, 1, 2, 4], np.float32).view(np.uint8).reshape(5, 4)
    scales[:, 4:6] = np.array([[0, 1], [2, 0], [1, 3], [0, 0], [3, 1]], np.uint8)
    image = np.zeros(IMAGE_BYTES, np.uint8)
    image[:2048] = x2.view(np.uint8).reshape(-1)
    image[2048:3328] = weights.view(np.uint8).reshape(-1)
    image[4096:4136] = scales.reshape(-1)
    prog = [I.ld(0, 0, 512), I.qact(0, 2, 0, 2, 256),
            I.mm(2048, 4096, 1024, 5, 2, 256, 5, 2, 0, 8),
            I.st(OUTPUT_AT, 1024, 10), I.halt()]
    yield 'int8_mm', image, prog, OUTPUT_AT, 10


def prepare(out):
    os.chdir(ROOT)
    cfg = target.config('configs/zcu102-qwen3-d128.toml')
    if target.arch_hash(cfg) != 3374276054:
        raise ValueError('Unexpected architecture hash')
    bit = BUILD/'zcu102_d128.bit'
    if B.sha(bit) != BIT_SHA:
        raise ValueError('Accepted bitstream hash mismatch')
    build_report = json.loads((BUILD/'report.json').read_text(encoding='utf-8'))
    if not build_report['passed']:
        raise ValueError('Build was not accepted')
    cases = []
    for name, image, prog, output_at, words in inputs(cfg):
        # Production Config is unchanged, including its full 1 GiB address space.
        machine = Machine(cfg, [prog], [image]).run(max_steps=1000)
        golden = machine.slices[0].dram[:IMAGE_BYTES].copy()
        expected = golden[output_at:output_at+words*4].copy()
        if name == 'copy':
            independent = image[:140]
        elif name == 'vadd':
            independent = (image[:512].view(np.float32) + image[1024:1536].view(np.float32)).view(np.uint8)
        else:
            independent = None  # The fixed upstream MX ISA simulator is the normative golden.
        if independent is not None and not np.array_equal(independent, expected):
            raise RuntimeError(name + ': independent arithmetic check failed')
        # Poison the entire output guard region so absent stores cannot pass.
        image[OUTPUT_AT:OUTPUT_AT+1024] = 0xA5
        # Re-run after poison: golden includes unchanged guards and exact store masks.
        del machine
        machine = Machine(cfg, [prog], [image]).run(max_steps=1000)
        golden = machine.slices[0].dram[:IMAGE_BYTES].copy()
        code = I.assemble(prog).astype('<u4').view(np.uint8)
        image[PROGRAM_AT:PROGRAM_AT+len(code)] = code
        golden[PROGRAM_AT:PROGRAM_AT+len(code)] = code
        prefix = out/name
        Path(str(prefix)+'-input.bin').write_bytes(image.tobytes())
        Path(str(prefix)+'-golden.bin').write_bytes(golden.tobytes())
        (out/(name+'-program.txt')).write_text('\n'.join(map(str, prog))+'\n', encoding='ascii')
        cases.append({'name': name, 'instructions': len(prog), 'output_at': output_at, 'output_words': words,
            'instruction_mix': dict(Counter(I.OPNAMES[p.op] for p in prog)),
            'dynamic_instructions': machine.slices[0].icount,
            'input_sha256': B.sha(Path(str(prefix)+'-input.bin')),
            'golden_sha256': B.sha(Path(str(prefix)+'-golden.bin')),
            'expected_output_u32': golden[output_at:output_at+words*4].view('<u4').tolist()})
        del machine
    B.save(out/'cases.json', cases)
    # Reuse the reviewed generator without changing its legacy Step8.2 path contract:
    # stage the NEW hardware export at an external alias of that path.
    alias = out/'hw-alias'
    destination = alias/'project/minimal.runs/impl_1/system_wrapper.hwdef'
    destination.parent.mkdir(parents=True)
    shutil.copyfile(BUILD/'zcu102_d128.hwdef', destination)
    if B.sha(destination) != B.sha(BUILD/'zcu102_d128.hwdef'):
        raise ValueError('Hardware export staging mismatch')
    fsbl = B.prepare_fsbl(out, alias, PATCH)
    inits = list((BUILD/'project').rglob('psu_init.tcl'))
    if not inits or len({B.sha(p) for p in inits}) != 1:
        raise ValueError('Missing/ambiguous matched PS initialization')
    init = out/'psu_init.tcl'
    shutil.copyfile(inits[0], init)
    sources = out/'sources'; sources.mkdir()
    for name in NAMES:
        shutil.copyfile(Path(__file__).parent/name, sources/name)
    # Include the reused generator, pin it as part of the preparation evidence.
    shutil.copyfile(Path(B.__file__), sources/'board_bringup.py')
    record = {'kind': 'zcu102-isa-preparation-v1', 'passed': True, 'evidence': 'isa',
              'bitstream': str(bit), 'bitstream_sha256': BIT_SHA,
              'hwdef_sha256': B.sha(destination), 'psu_init_sha256': B.sha(init),
              'config_sha256': B.sha(CONFIG), 'cases': cases, 'fsbl': fsbl,
              'source_sha256': {p.name: B.sha(p) for p in sources.iterdir()},
              'note': 'No hardware connection. Production 1GiB Config; only tiny pages touched.'}
    B.save(out/'prepared.json', record)
    return record


def verify_prepared(folder):
    p = json.loads((folder/'prepared.json').read_text(encoding='utf-8'))
    if not p['passed'] or B.sha(Path(p['bitstream'])) != BIT_SHA or p['bitstream_sha256'] != BIT_SHA:
        raise ValueError('Preparation/bitstream mismatch')
    if B.sha(CONFIG) != p['config_sha256'] or B.sha(folder/'psu_init.tcl') != p['psu_init_sha256']:
        raise ValueError('Configuration/PS init changed')
    f = p['fsbl']
    if B.sha(Path(f['elf'])) != f['elf_sha256'] or f['hwdef_sha256'] != B.sha(BUILD/'zcu102_d128.hwdef'):
        raise ValueError('FSBL does not match accepted hardware')
    symbols = B.elf_symbols(Path(f['elf']))
    if any(f[key] != symbols[sym] for key, sym in [('flag_address', 'Lab_DdrReadyFlag'), ('spd_address', 'Lab_SpdData')]):
        raise ValueError('FSBL diagnostic symbol mismatch')
    for name, digest in p['source_sha256'].items():
        if B.sha(folder/'sources'/name) != digest or B.sha(Path(__file__).parent/name) != digest:
            raise ValueError('Prepared source changed; prepare again: '+name)
    for c in p['cases']:
        for kind in ('input', 'golden'):
            if B.sha(folder/(c['name']+'-'+kind+'.bin')) != c[kind+'_sha256']:
                raise ValueError('Test asset mismatch')
    return p


def board_report(out, prep, h, before, process):
    checks = {k: h.get(k) == '1' for k in ('passed', 'fpga_programmed', 'psu_initialized',
              'apu_reset_and_halted', 'jtag_frequency_restored', 'scratch_restored', 'boot_jtag')}
    checks['process'] = process['exit_code'] == 0
    runs, comparisons = [], []
    for c in prep['cases']:
        name = c['name']
        for repetition in range(2):
            key = f'{name}.{repetition}'
            actual_path = out/(key+'-actual.bin')
            golden = (Path(prep['folder'])/(name+'-golden.bin')).read_bytes()
            actual = actual_path.read_bytes() if actual_path.exists() else b''
            mismatch = [i for i, (a,b) in enumerate(zip(actual, golden)) if a != b]
            equal = len(actual) == len(golden) and not mismatch
            status = int(h.get(key+'.status', '0'))
            cycles = int(h.get(key+'.cycles', '0'))
            comparison = {'run_id': key, 'bitwise_equal_entire_image_and_guards': equal,
                          'bytes_compared': len(actual), 'first_mismatching_byte_offsets': mismatch[:16],
                          'actual_sha256': B.sha(actual_path) if actual_path.exists() else None}
            comparisons.append(comparison)
            checks[key] = equal and status & 9 == 9 and not status & 0x312 and cycles > 0
            if h.get(key+'.complete') != '1':
                checks[key] = False
                continue
            snapshots = []
            for which in ('before','after'):
                prefix = key+'.'+which+'.'
                sequence = int(h[prefix+'sequence'])
                snapshots.append({'reset_id': out.name, 'consistent': h[prefix+'consistent'] == '1',
                    'sequence': sequence, 'values': {k: int(h[prefix+k]) for k in
                    ('UPTIME','RUNNING','MXU_BUSY','MXU_MAC','VPU_BUSY','QNT_BUSY','DMA_BUSY',
                     'TMEM_DENY','DRAM_RD','DRAM_WR','DRAM_WAIT','INSTR','MXU_STARVE')}})
            runs.append({'run_id': key, 'phase': 'prefill',
                'phase_semantics': 'ISA microtest, not LLM prefill', 'cycles': cycles,
                'counters': {'regmap': 5, 'scope': 'run_only', 'dram_beat_bytes': 64,
                    'before': snapshots[0], 'after': snapshots[1]},
                'completion': {'halted': bool(status & 1), 'wr_idle': bool(status & 8),
                    'output_visible': len(actual) == IMAGE_BYTES}})
    checks['upstream_unchanged'] = before == B.manifest()
    passed = all(checks.values()) and len(runs) == 6
    return {'schema_version': 'observability-v1', 'evidence': 'board', 'passed': passed,
        'meaning': 'D128 real ISA microtests; no Qwen inference or token performance',
        'checks': checks, 'comparisons': comparisons,
        'condition': {'target': 'ZCU102-xczu9eg-ffvb1156-2-e', 'implementation_id': 'd128-isa-jtag-v1',
            'quantization': 'int8-mx-and-fp32-vpu', 'cache_state': 'cold', 'clock_khz': 49995.0025,
            'model': {'id': 'no-model-fixed-ISA-microtests', 'revision': 'v1',
                      'weights_sha256': hashlib.sha256(json.dumps(prep['cases'], sort_keys=True).encode()).hexdigest()},
            'workload': {'prompt': 'copy/vadd/int8_mm, two runs each; no language tokens',
                'prompt_token_ids': [0], 'max_new_tokens': 1, 'batch_size': 1,
                'context_capacity': 2, 'prefill_chunk': 1, 'sampling': 'greedy'},
            'architecture': {'S': 1, 'D': 128, 'MCOLS': 2, 'ACT_ROWS': 2, 'channels': 2,
                'physical_ddr': '0x20000000..0x5fffffff', 'interleave_bytes': 64, 'CHASH': False},
            'environment': {'python': platform.python_version(), 'numpy': np.__version__, 'vivado': '2018.3'},
            'transport': {'kind': 'JTAG-XSCT-DAP', 'cache_visibility': 'No OS; all CPUs halted; physical DAP staging/readback'}},
        'provenance': {'source_sha256': prep['source_sha256'], 'bitstream_sha256': BIT_SHA,
            'git_head': B.git_head(), 'prepared': prep, 'hardware': h, 'process': process,
            'counter_caveat': 'SNAP run_only window includes slow JTAG polling; window bandwidth is not peak DDR bandwidth',
            'contract_placeholders': 'v1 model/token/phase fields are explicit microtest placeholders; no model metrics',
            'clock_source': 'Vivado PS-derived 49.9950025MHz, not physical clock calibration'},
        'samples': [{'request_id': 'isa-microtests', 'session_id': out.name, 'status': 'ok' if passed else 'error',
            'warmup': False, 'output_tokens': 0,
            'timing': {'ttft_ms': None, 'prefill_host_ms': None, 'decode_step_ms': None, 'inter_token_ms': None},
            'pl_runs': runs or None, 'experts': None, 'transfers': None}]}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--prepare-only', action='store_true')
    mode.add_argument('--execute', type=Path, metavar='PREPARED_FOLDER')
    ap.add_argument('--jtag-cold-boot-confirmed', action='store_true')
    args = ap.parse_args()
    if args.execute and not args.jtag_cold_boot_confirmed:
        ap.error('Requires powered-off Linux and cold JTAG boot, confirmed by operator')
    out = external(BASE/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    out.mkdir(parents=True, exist_ok=False)
    before = B.manifest(); B.save(out/'upstream-before.json', before)
    server = None
    result = {'passed': False, 'scope': 'offline preparation' if args.prepare_only else 'board ISA microtests'}
    try:
        if args.prepare_only:
            result = prepare(out)
        else:
            folder = external(args.execute)
            prep = verify_prepared(folder); prep['folder'] = str(folder)
            # Only start our own server if no server already listens; never kill another.
            with socket.socket() as s:
                listening = s.connect_ex(('127.0.0.1', 3121)) == 0
            if not listening:
                log = (out/'hw_server.log').open('wb')
                server = subprocess.Popen([str(B.SDK/'bin/hw_server.bat'), '-s', 'tcp::3121'],
                    cwd=out, stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
                for _ in range(40):
                    with socket.socket() as s:
                        if s.connect_ex(('127.0.0.1', 3121)) == 0: break
                    time.sleep(.25)
                else: raise RuntimeError('hw_server not ready')
            f = prep['fsbl']
            process = B.run([B.SDK/'bin/xsct.bat', folder/'sources/isa_selftest.tcl', out, folder,
                prep['bitstream'], folder/'psu_init.tcl', f['elf'], f['flag_address'], f['spd_address']],
                out, 'hardware', 900)
            h = B.tsv(out/'hardware.tsv')
            result = board_report(out, prep, h, before, process)
            B.save(out/'report.json', result)
            validation = subprocess.run([sys.executable, str(ROOT/'tools/observability_report.py'),
                str(out/'report.json'), '--output', str(out/'validation')], cwd=ROOT,
                capture_output=True, text=True, encoding='utf-8', timeout=30)
            (out/'validation.log').write_text(validation.stdout+validation.stderr, encoding='utf-8')
            result['validation_exit_code'] = validation.returncode
            result['passed'] = result['passed'] and validation.returncode == 0
    except Exception as exc:
        import traceback
        result.update(passed=False, error=str(exc), traceback=traceback.format_exc())
    finally:
        after = B.manifest(); B.save(out/'upstream-after.json', after)
        result['upstream_unchanged'] = before == after
        result['passed'] = result['passed'] and result['upstream_unchanged']
        B.save(out/'report.json', result)
        if server is not None and server.poll() is None:
            subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'], capture_output=True, timeout=30)
    print(json.dumps({'passed': result['passed'], 'report': str(out/'report.json')}, ensure_ascii=False), flush=True)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
