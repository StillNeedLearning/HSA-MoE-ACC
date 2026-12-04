"""Read-only upstream compatibility audit using Vivado 2018.3 batch processes."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = ROOT / 'third_party/opentpu'
PART = 'xczu9eg-ffvb1156-2-e'
FP = ['vpu/otpu_fp.sv', 'vpu/otpu_fpipe.sv']
PKG = ['top/otpu_pkg.sv']
RAM = ['tech/generic/otpu_tech_ram.sv']
SE = ['vpu/otpu_se_comp.sv', 'vpu/otpu_se_tail.sv']
CORE = FP + PKG + RAM + ['mem/otpu_tmem.sv', 'mem/otpu_actram.sv', 'seq/otpu_seq.sv',
    'vpu/otpu_vtree.sv', 'dma/otpu_dma.sv', 'mxu/otpu_mxu.sv', 'tech/xilinxus/otpu_tech_dsp.sv',
    'vpu/otpu_quant.sv'] + SE + ['vpu/otpu_vpu.sv', 'top/otpu_coll.sv', 'top/otpu_slice.sv']
STAGES = [
    ('environment', 'environment', None, []),
    ('minimal_synth', 'minimal_synth', 'minimal_register', []),
    ('ps_ip', 'ps_ip', None, []),
    ('ctrl', 'rtl', 'otpu_ctrl', ['shell/otpu_ctrl.sv']),
    ('package', 'rtl', 'otpu_tmem_breq', PKG),
    ('tmem', 'rtl', 'otpu_tmem', RAM + ['mem/otpu_tmem.sv']),
    ('actram', 'rtl', 'otpu_actram', RAM + ['mem/otpu_actram.sv']),
    ('seq', 'rtl', 'otpu_seq', PKG + RAM + ['seq/otpu_seq.sv']),
    ('mxu', 'rtl', 'otpu_mxu', FP + PKG + RAM + ['mem/otpu_actram.sv', 'tech/xilinxus/otpu_tech_dsp.sv', 'mxu/otpu_mxu.sv']),
    ('dma', 'rtl', 'otpu_dma', FP + PKG + RAM + ['vpu/otpu_vtree.sv'] + SE + ['dma/otpu_dma.sv']),
    ('quant', 'rtl', 'otpu_quant', FP + PKG + RAM + ['vpu/otpu_quant.sv']),
    ('vpu', 'rtl', 'otpu_vpu', FP + PKG + RAM + ['vpu/otpu_vtree.sv'] + SE + ['vpu/otpu_vpu.sv']),
    ('slice', 'rtl', 'otpu_slice', CORE),
]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def manifest(root):
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(root.rglob('*')) if p.is_file()}


def git_head():
    try:
        return subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def safe_path(path):
    # Paths passed through Windows cmd and Tcl must not contain shell/Tcl metacharacters.
    text = path.resolve().as_posix()
    if not re.fullmatch(r'[A-Za-z0-9_:/.-]+', text):
        raise ValueError('Vivado workspace/install paths must be ASCII without shell metacharacters')
    return text


def read_result(path):
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        key, value = line.split('\t', 1)
        out[key] = bytes.fromhex(value).decode('utf-8')
    return out


def diagnostics(text):
    rows = []
    for line in text.splitlines():
        if re.search(r"\b(ERROR|CRITICAL WARNING):|license.*(fail|denied|not available)|Got license|couldn't read file|Access is denied|not recognized", line, re.I):
            rows.append(line)
    return list(dict.fromkeys(rows))


def stop_process_tree(proc):
    # Only our own newly launched Vivado/cmd process tree is terminated on timeout.
    if proc.poll() is None:
        subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], capture_output=True, timeout=30)
        proc.wait(timeout=30)


def run_stage(out, tcl, rtl, launcher, item, timeout):
    name, mode, top, files = item
    work = out / name
    work.mkdir()
    cfg = work / 'inputs.tcl'
    cfg.write_text('set top {' + (top or '') + '}\nset files {' + ' '.join(files) + '}\n', encoding='ascii')
    command = [str(launcher), '-mode', 'batch', '-nojournal', '-nolog', '-notrace',
               '-source', str(tcl), '-tclargs', mode, PART, str(rtl), str(cfg)]
    start = time.monotonic()
    record = {'name': name, 'mode': mode, 'top': top, 'files': files, 'defines': ['SYNTHESIS', 'OTPU_FPGA_INIT'],
              'parameter_overrides': {}, 'log': str(work / 'console.log'), 'command': command,
              'exit_code': None, 'timed_out': False, 'launch_error': None}
    print(f'START {name}', flush=True)
    with (work / 'console.log').open('wb') as log:
        proc = None
        try:
            proc = subprocess.Popen(['cmd.exe', '/d', '/s', '/c', subprocess.list2cmdline(command)],
                                    cwd=work, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                record['exit_code'] = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                record['timed_out'] = True
                stop_process_tree(proc)
                record['exit_code'] = proc.returncode
        except OSError as exc:
            record['launch_error'] = str(exc)
        except BaseException:
            if proc is not None:
                stop_process_tree(proc)
            raise
    record['host_elapsed_s'] = round(time.monotonic() - start, 3)
    record['result'] = read_result(work / 'result.tsv')
    text = (work / 'console.log').read_bytes().decode('utf-8', errors='replace')
    record['diagnostics'] = diagnostics(text)
    record['tool_script_read_failure'] = "couldn't read file" in text and 'ERROR: [Synth ' not in text
    ip_status = work / 'ip_status.txt'
    if ip_status.is_file():
        status_text = ip_status.read_text(encoding='utf-8', errors='replace')
        included = any('ps_probe' in line and any(cell.strip() == 'Included' for cell in line.split('|'))
                       for line in status_text.splitlines())
        record['ip_license'] = {'reported': 'Included' if included else 'unknown',
                                'source': str(ip_status), 'sha256': sha(ip_status)}
    record['syntax_findings'] = []
    for line in record['diagnostics']:
        if re.search(r'not supported|syntax error|unexpected token', line, re.I):
            match = re.search(r'\[([^\[\]]+\.sv):(\d+)\]', line)
            finding = {'diagnostic': line, 'file': None, 'line': None}
            if match:
                source = Path(match[1])
                relative = source.relative_to(rtl).as_posix()
                line_number = int(match[2])
                finding.update(file='rtl/' + relative, line=line_number,
                               source_line=source.read_text(encoding='utf-8').splitlines()[line_number - 1])
            record['syntax_findings'].append(finding)
    record['passed'] = record['exit_code'] == 0 and record['result'].get('passed') == '1'
    record['log_sha256'] = sha(work / 'console.log')
    save(work / 'stage.json', record)
    print(f"END {name}: passed={record['passed']} exit={record['exit_code']} seconds={record['host_elapsed_s']}", flush=True)
    return record


def run_with_read_retries(out, tcl, rtl, launcher, item, timeout):
    attempts = [run_stage(out, tcl, rtl, launcher, item, timeout)]
    # Existing files have intermittently failed inside Vivado's own source command.
    # Retry only that startup condition, never a diagnosed RTL error or license denial.
    while item[1] == 'rtl' and attempts[-1]['tool_script_read_failure'] and len(attempts) < 3:
        retry = (item[0] + '_read_retry' + str(len(attempts)), *item[1:])
        attempts.append(run_stage(out, tcl, rtl, launcher, retry, timeout))
    return {**attempts[-1], 'name': item[0], 'attempts': attempts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vivado-home', type=Path, default=Path('D:/Xilinx/Vivado/2018.3'))
    parser.add_argument('--work-root', type=Path, default=Path('D:/workspace/moe_lab/output/vivado-preflight'))
    parser.add_argument('--stage-timeout', type=int, default=600)
    args = parser.parse_args()
    if not 30 <= args.stage_timeout <= 1800:
        parser.error('stage timeout must be 30..1800 seconds')
    safe_path(args.work_root)
    safe_path(args.vivado_home)
    out = args.work_root.resolve() / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    # Refuse any work root inside upstream, including aliases resolved by Path.resolve().
    if out.is_relative_to(UPSTREAM.resolve()):
        parser.error('work root must be outside third_party/opentpu')
    out.mkdir(parents=True, exist_ok=False)
    print('REPORT ' + str(out / 'report.json'), flush=True)
    report = {'kind': 'vivado-2018.3-readonly-preflight', 'part': PART, 'passed': False, 'completed': False,
              'meaning': 'compatibility/toolchain audit, not RTL simulation, implementation or board acceptance',
              'git_head': git_head(), 'python': platform.python_version(), 'stages': [],
              'workspace': str(out), 'stage_timeout_s': args.stage_timeout,
              'source_sha256': {p: sha(ROOT / p) for p in ['boards/zcu102/vivado_preflight.py',
                                  'boards/zcu102/vivado_preflight.tcl', 'boards/zcu102/vivado-preflight.md']}}
    snapshots = out / 'probe-sources'
    snapshots.mkdir()
    for relative in report['source_sha256']:
        shutil.copyfile(ROOT / relative, snapshots / Path(relative).name)
    before = manifest(UPSTREAM)
    save(out / 'upstream-before.json', before)
    original_rtl = UPSTREAM / 'rtl'
    rtl = out / 'rtl'
    shutil.copytree(original_rtl, rtl)
    report['staging_byte_identical'] = manifest(original_rtl) == manifest(rtl)
    tcl = out / 'vivado_preflight.tcl'
    shutil.copyfile(Path(__file__).with_suffix('.tcl'), tcl)
    launcher = args.vivado_home / 'bin/vivado.bat'
    report['launcher'] = str(launcher)
    save(out / 'report.json', report)
    try:
        if not launcher.is_file():
            raise FileNotFoundError(str(launcher))
        if not report['staging_byte_identical']:
            raise RuntimeError('RTL staging hash mismatch')
        for item in STAGES:
            stage = run_with_read_retries(out, tcl, rtl, launcher.resolve(), item, args.stage_timeout)
            report['stages'].append(stage)
            save(out / 'report.json', report)
        report['completed'] = all(s['result'].get('finished') == '1' and not s['timed_out'] for s in report['stages'])
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        report['orchestration_error'] = f'{type(exc).__name__}: {exc}'
    finally:
        after = manifest(UPSTREAM)
        save(out / 'upstream-after.json', after)
        report['upstream_unchanged'] = before == after
        report['changed_upstream_files'] = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        report['passed'] = report['completed'] and report['upstream_unchanged'] and all(s['passed'] for s in report['stages'])
        report['direct_rtl_passes'] = [s['top'] for s in report['stages'] if s['mode'] == 'rtl' and s['passed']]
        stages = {s['name']: s for s in report['stages']}
        env = stages.get('environment', {}).get('result', {})
        mini = stages.get('minimal_synth', {}).get('result', {})
        ip = stages.get('ps_ip', {}).get('result', {})
        report['toolchain'] = {'version': env.get('version_short'), 'device_status': env.get('device.status'),
                              'ip_catalog_status': env.get('ip_catalog.status'),
                              'synthesis_probe': mini.get('synthesis.status'),
                              'optimization_probe': mini.get('optimization.status'),
                              'ps_ip_create': ip.get('ip_create.status'), 'ps_ip_generate': ip.get('ip_generate.status'),
                              'ps_ip_license': stages.get('ps_ip', {}).get('ip_license'),
                              'license_scope': 'Only the performed minimal synthesis/optimization and PS IP generation; no full implementation/OOC-IP license claim.'}
        report['tool_script_read_failures'] = [
            {'stage': s['name'], 'attempt': a['name'], 'log': a['log'], 'diagnostics': a['diagnostics']}
            for s in report['stages'] for a in s['attempts'] if a['tool_script_read_failure']]
        report['syntax_findings'] = [{'stage': s['name'], **f} for s in report['stages'] for f in s.get('syntax_findings', [])]
        report['blockers'] = [{'stage': s['name'], 'top': s['top'], 'diagnostics': s['diagnostics'],
                               'tcl_errors': {k: v for k, v in s['result'].items() if k.endswith(('.message', '.errorinfo'))}}
                              for s in report['stages'] if not s['passed']]
        save(out / 'report.json', report)
    print(json.dumps({'passed': report['passed'], 'completed': report['completed'], 'report': str(out / 'report.json')}, ensure_ascii=False), flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
