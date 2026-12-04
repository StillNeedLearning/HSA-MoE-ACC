"""Step 8.3a: stage narrowly adapted upstream RTL, elaborate, then OOC synthesize.

All generated files are outside Git; no board access, bitstream or model execution.
Use the repository venv. See zcu102-slice-ooc.md for scope and commands.
"""
import argparse
from datetime import datetime, timezone
import difflib
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / 'third_party/opentpu'
CORE = ['vpu/otpu_fp.sv', 'vpu/otpu_fpipe.sv', 'top/otpu_pkg.sv',
        'tech/generic/otpu_tech_ram.sv', 'mem/otpu_tmem.sv', 'mem/otpu_actram.sv',
        'seq/otpu_seq.sv', 'vpu/otpu_vtree.sv', 'dma/otpu_dma.sv', 'mxu/otpu_mxu.sv',
        'tech/xilinxus/otpu_tech_dsp.sv', 'vpu/otpu_quant.sv', 'vpu/otpu_se_comp.sv',
        'vpu/otpu_se_tail.sv', 'vpu/otpu_vpu.sv', 'top/otpu_coll.sv', 'top/otpu_slice.sv']
PARAMETERS = dict(S=1, SID=0, D=32, MCOLS=8, LANES=8, ACT_BLOCKS=64,
                  TMEM_WORDS=16384, IMEM_WORDS=4096, TMEM_IMPL=0, RPB=64, WPB=1,
                  TMEM_PMP=0, MXU_PUMP=0, ACT_UCOLS=0, XPOST=0,
                  TMEM_STYLE='block', IMEM_STYLE='block', IMEM_WC_STYLE='block',
                  MXU_RF_STYLE='block', MXU_FIFO_STYLE='block')
SOURCES = ['vivado2018_adapter.py', 'zcu102_slice_ooc.tcl', 'zcu102-slice-ooc.md']


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def manifest():
    return {p.relative_to(UPSTREAM).as_posix(): sha(p) for p in sorted(UPSTREAM.rglob('*')) if p.is_file()}


def git_head():
    try:
        return subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT,
                                       text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def adapt(text):
    """Only declaration types; preserve expressions, literals, ports and line numbers.

    Static strings become untyped packed string constants accepted by 2018.3.
    Do not touch dynamic strings or suppress any synthesis diagnostics.
    """
    return re.subn(r'\b(parameter|localparam)\s+string(?=\s+[A-Za-z_])', r'\1       ', text)


def tsv(path):
    result = {}
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            k, v = line.split('\t', 1)
            result[k] = bytes.fromhex(v).decode('utf-8')
    return result


def run(command, work, timeout):
    if any(not re.fullmatch(r'[A-Za-z0-9_:/\\.=-]+', str(x)) for x in command):
        raise ValueError('Launcher arguments must be safe ASCII paths/flags')
    start = time.monotonic()
    with (work/'console.log').open('wb') as log:
        process = subprocess.Popen(['cmd.exe', '/d', '/s', '/c',
                                    subprocess.list2cmdline(list(map(str, command)))],
                                   cwd=work, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            code = process.wait(timeout=timeout)
        except BaseException:
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True, timeout=30)
            process.wait(timeout=30)
            raise
    return dict(command=list(map(str, command)), exit_code=code,
                host_elapsed_s=round(time.monotonic()-start, 3),
                console_sha256=sha(work/'console.log'), result=tsv(work/'result.tsv'))


def resources(path):
    rows = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        cells = [x.strip() for x in line.split('|')[1:-1]]
        if len(cells) != 5:
            continue
        label = cells[0].rstrip('*').strip()
        try:
            rows[label] = dict(used=float(cells[1]), available=float(cells[3]), utilization_pct=float(cells[4]))
        except ValueError:
            continue
    keys = dict(lut='CLB LUTs', ff='CLB Registers', bram_tiles='Block RAM Tile',
                ramb36='RAMB36/FIFO', ramb18='RAMB18', dsp='DSPs')
    # Exact RAM primitive subrow labels vary; keep all source rows for audit.
    result = {key: rows[name] for key, name in keys.items() if name in rows}
    for key in ('lut', 'ff', 'bram_tiles', 'dsp'):
        if key not in result:
            raise ValueError('Missing utilization row: ' + key)
    result['raw_numeric_rows'] = rows
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vivado', type=Path, default=Path('D:/Xilinx/Vivado/2018.3/bin/vivado.bat'))
    parser.add_argument('--elaborate-only', action='store_true')
    parser.add_argument('--timeout', type=int, default=7200, help='per synthesis stage seconds')
    args = parser.parse_args()
    out = Path('D:/workspace/moe_lab/output/zcu102-slice-ooc')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True, exist_ok=False)
    print('OUTPUT '+str(out), flush=True)
    before = manifest()
    save(out/'upstream-before.json', before)
    source_dir = out/'sources'; source_dir.mkdir()
    for name in SOURCES:
        shutil.copyfile(Path(__file__).parent/name, source_dir/name)
    report = dict(kind='zcu102-slice-ooc-v1', evidence='synthesis', passed=False,
                  part='xczu9eg-ffvb1156-2-e', git_head=git_head(), parameters=PARAMETERS,
                  clock_target_mhz=100, mode='elaboration-only' if args.elaborate_only else 'ooc-synthesis',
                  environment=dict(python=platform.python_version(), os=platform.platform()),
                  source_sha256={n: sha(source_dir/n) for n in SOURCES},
                  adaptation=[], stages=[], limitations=[
                      'No PS/AXI/DDR shell, collective engine, place/route, bitstream, hardware or Qwen execution.',
                      'Top is the full otpu_slice boundary; inputs are external, never tied to constants/stubs.',
                      'Timing is internal core-clock register-to-register synthesis estimate, NOT achieved Fmax.',
                      'External I/O delays are not specified. clk_f/p_clk are unused in this unpumped non-XPOST configuration.',
                      'D=32/limited local memories are a resource probe, NOT the Qwen3-0.6B production configuration.'])
    try:
        staged = out/'adapted'; staged.mkdir()
        patches = []
        for name in CORE:
            original = UPSTREAM/'rtl'/name
            raw = original.read_bytes()
            text = raw.decode('utf-8')
            changed, count = adapt(text)
            target = staged/name; target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(changed.encode('utf-8') if count else raw)
            changes = [dict(line=i, before=a, after=b) for i, (a, b) in
                       enumerate(zip(text.splitlines(), changed.splitlines()), 1) if a != b]
            report['adaptation'].append(dict(file=name, replacements=count, changes=changes,
                                             original_sha256=sha(original), adapted_sha256=sha(target)))
            patches.extend(difflib.unified_diff(text.splitlines(True), changed.splitlines(True),
                                              fromfile='upstream/'+name, tofile='adapted/'+name))
        (out/'adaptation.diff').write_text(''.join(patches), encoding='utf-8')
        generics = [f'{key}="{value}"' if isinstance(value, str) else f'{key}={value}' for key, value in PARAMETERS.items()]
        cfg = 'set rtl {'+staged.as_posix()+'}\nset files [list '+' '.join('{'+x+'}' for x in CORE)+']\n'
        cfg += 'set generics [list '+' '.join('{'+x+'}' for x in generics)+']\n'
        for mode, top in [('quant', 'otpu_quant'), ('slice', 'otpu_slice')] + ([] if args.elaborate_only else [('synth', 'otpu_slice')]):
            work = out/mode; work.mkdir()
            (work/'config.tcl').write_text(cfg, encoding='ascii')
            print('START '+mode, flush=True)
            stage = run([args.vivado, '-mode', 'batch', '-nojournal', '-nolog', '-notrace',
                         '-source', source_dir/'zcu102_slice_ooc.tcl', '-tclargs', mode, top], work, args.timeout)
            report['stages'].append(stage)
            save(work/'process.json', stage)
            print('END '+mode+': exit='+str(stage['exit_code'])+', passed='+stage['result'].get('passed', 'missing'), flush=True)
            if stage['exit_code'] or stage['result'].get('passed') != '1':
                raise RuntimeError(mode+' failed; see '+str(work/'console.log'))
        if args.elaborate_only:
            report['passed'] = True
        else:
            report['resources'] = resources(out/'synth/utilization.txt')
            values = report['stages'][-1]['result']
            report['resources']['uram'] = dict(used=int(values['uram_used']), available=0, utilization_pct=None)
            report['timing'] = {k: v for k, v in values.items() if k.startswith('timing.')}
            report['within_device_capacity'] = all(report['resources'][k]['used'] <= report['resources'][k]['available'] for k in ('lut','ff','bram_tiles','dsp'))
            report['passed'] = (values['blackbox_count'] == '0' and values['uram_used'] == '0'
                                and report['within_device_capacity'] and 'timing.setup_slack_ns' in values)
            report['artifacts'] = {p.name: dict(path=str(p), sha256=sha(p)) for p in (out/'synth').iterdir() if p.is_file()}
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        after = manifest(); save(out/'upstream-after.json', after)
        report['upstream_unchanged'] = before == after
        report['passed'] = report['passed'] and report['upstream_unchanged']
        save(out/'report.json', report)
    print(json.dumps(dict(passed=report['passed'], report=str(out/'report.json')), ensure_ascii=False), flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
