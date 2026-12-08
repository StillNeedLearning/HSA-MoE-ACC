"""Validate and summarize observability-v1 JSON; never touches a board or model."""
import argparse
import hashlib
import json
import math
import platform
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COUNTERS = {"UPTIME", "RUNNING", "MXU_BUSY", "MXU_MAC", "VPU_BUSY", "QNT_BUSY",
            "DMA_BUSY", "TMEM_DENY", "DRAM_RD", "DRAM_WR", "DRAM_WAIT", "INSTR",
            "MXU_STARVE"}
BUSY = ("RUNNING", "MXU_BUSY", "MXU_MAC", "VPU_BUSY", "QNT_BUSY", "DMA_BUSY",
        "TMEM_DENY", "DRAM_WAIT", "MXU_STARVE")
VARY = ("quantization", "implementation_id", "architecture", "clock_khz", "transport")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(value, name, integer=False, positive=False):
    require(type(value) in ((int,) if integer else (int, float)), f"{name}: expected number")
    require(math.isfinite(value) and (value > 0 if positive else value >= 0),
            f"{name}: expected finite {'positive' if positive else 'nonnegative'} value")
    return value


def nonempty(value, name):
    require(isinstance(value, str) and bool(value.strip()), f"{name}: expected nonempty string")


def sha_value(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def stats(values, total):
    """Nearest-rank percentiles: sorted[ceil(p*n)-1], including n=1."""
    v = sorted(values)
    return {"n": len(v), "missing": total - len(v),
            "mean": sum(v) / len(v) if v else None,
            "p50": v[math.ceil(.5 * len(v)) - 1] if v else None,
            "p95": v[math.ceil(.95 * len(v)) - 1] if v else None,
            "min": v[0] if v else None, "max": v[-1] if v else None}


def validate_condition(doc):
    require(doc['schema_version'] == 'observability-v1', 'unsupported schema_version')
    require(doc['evidence'] in ('synthetic', 'isa', 'rtl', 'board'), 'invalid evidence')
    c = doc['condition']
    for key in ('target', 'implementation_id', 'quantization'):
        nonempty(c[key], key)
    require(c['cache_state'] in ('cold', 'warm'), 'cache_state must be cold or warm')
    m, w = c['model'], c['workload']
    for key in ('id', 'revision'):
        nonempty(m[key], 'model.' + key)
    require(sha_value(m['weights_sha256']), 'invalid model weights_sha256')
    require(w['sampling'] == 'greedy', 'v1 supports greedy only')
    require(isinstance(w['prompt'], str), 'prompt must be a string')
    require(isinstance(w['prompt_token_ids'], list) and len(w['prompt_token_ids']) > 0,
            'prompt_token_ids must be a nonempty list')
    for x in w['prompt_token_ids']:
        number(x, 'token id', integer=True)
    for key in ('max_new_tokens', 'batch_size', 'context_capacity', 'prefill_chunk'):
        number(w[key], 'workload.' + key, integer=True, positive=True)
    require(w['batch_size'] == 1, 'v1 supports batch 1 only')
    require(len(w['prompt_token_ids']) + w['max_new_tokens'] <= w['context_capacity'],
            'workload exceeds context capacity')
    for key in ('architecture', 'environment', 'transport'):
        require(isinstance(c[key], dict) and bool(c[key]), key + ' must be a nonempty object')
    if c['clock_khz'] is not None:
        number(c['clock_khz'], 'clock_khz', positive=True)
    p = doc['provenance']
    require(isinstance(p['source_sha256'], dict) and bool(p['source_sha256']), 'missing source hashes')
    require(all(sha_value(v) for v in p['source_sha256'].values()), 'invalid source hash')
    require(p['bitstream_sha256'] is None or sha_value(p['bitstream_sha256']), 'invalid bitstream hash')
    if doc['evidence'] == 'board':
        require(sha_value(p['bitstream_sha256']), 'board report requires bitstream hash')
        number(c['clock_khz'], 'board clock_khz', positive=True)
    return c


def counter_delta(counter):
    """Reject resets/decreases; never guess whether a decrease is wrap or reset."""
    number(counter['regmap'], 'regmap', integer=True, positive=True)
    require(counter['regmap'] >= 2, 'free counters require REGMAP >= 2')
    require(counter['scope'] in ('run_only', 'load_and_run', 'window'), 'invalid counter scope')
    before, after = counter['before'], counter['after']
    nonempty(before['reset_id'], 'reset_id')
    require(before['reset_id'] == after['reset_id'], 'counter reset inside interval')
    require(before['consistent'] is True and after['consistent'] is True, 'inconsistent SNAP')
    a, b = before['values'], after['values']
    require(a.keys() == b.keys() and 'UPTIME' in a, 'snapshots must have same counters and UPTIME')
    require(a.keys() <= COUNTERS, 'unknown counter')
    require('MXU_STARVE' not in a or counter['regmap'] >= 3, 'MXU_STARVE requires REGMAP >= 3')
    d = {}
    for k in a:
        number(a[k], k, integer=True)
        number(b[k], k, integer=True)
        require(a[k] < 2**64 and b[k] < 2**64, 'counter must fit uint64')
        require(b[k] >= a[k], 'counter decreased: reset/wrap must be split by collector')
        d[k] = b[k] - a[k]
    require(d['UPTIME'] > 0, 'snapshot window must be positive')
    for k in BUSY:
        if k in d:
            require(d[k] <= d['UPTIME'], k + ' exceeds window')
    number(counter['dram_beat_bytes'], 'dram_beat_bytes', integer=True, positive=True)
    return d


def summarize(doc):
    c = validate_condition(doc)
    samples = doc['samples']
    require(isinstance(samples, list) and bool(samples), 'samples must be a nonempty list')
    ids, run_ids = set(), set()
    metrics, totals = {}, {}
    good, excluded = 0, {'warmup': 0, 'error': 0, 'timeout': 0}
    expert_sums = {'lookups': 0, 'hits': 0, 'misses': 0, 'refill_bytes': 0, 'wait_ms': 0}
    expert_n, pl_request_n, transfers, run_rows, generated = 0, 0, [], [], []

    def add(key, value):
        totals[key] = totals.get(key, 0) + 1
        if value is not None:
            metrics.setdefault(key, []).append(number(value, key))

    for s in samples:
        nonempty(s['request_id'], 'request_id')
        nonempty(s['session_id'], 'session_id')
        require(s['request_id'] not in ids, 'duplicate request_id')
        ids.add(s['request_id'])
        require(s['status'] in ('ok', 'error', 'timeout'), 'invalid status')
        require(type(s['warmup']) is bool, 'warmup must be boolean')
        if s['warmup'] or s['status'] != 'ok':
            excluded['warmup' if s['warmup'] else s['status']] += 1
            continue
        good += 1
        n = number(s['output_tokens'], 'output_tokens', integer=True)
        require(n <= c['workload']['max_new_tokens'], 'too many output tokens')
        generated.append(n)
        t = s['timing']
        require(n > 0 or t['ttft_ms'] is None, 'no token cannot have TTFT')
        add('ttft_ms', t['ttft_ms'])
        add('prefill_host_ms', t['prefill_host_ms'])
        steps = t['decode_step_ms']
        if steps is not None:
            require(isinstance(steps, list) and len(steps) == max(n - 1, 0), 'decode length != tokens-1')
            for x in steps:
                number(x, 'decode_step_ms')
        add('decode_request_mean_ms', sum(steps) / len(steps) if steps else None)
        # Each successful request contributes tokens-1 expected decode intervals.
        totals['decode_step_ms'] = totals.get('decode_step_ms', 0) + max(n - 1, 0)
        metrics.setdefault('decode_step_ms', []).extend(steps or [])
        token_steps = t['inter_token_ms']
        if token_steps is not None:
            require(isinstance(token_steps, list) and len(token_steps) == max(n - 1, 0),
                    'inter-token length != tokens-1')
            for x in token_steps:
                number(x, 'inter_token_ms')
        totals['inter_token_ms'] = totals.get('inter_token_ms', 0) + max(n - 1, 0)
        metrics.setdefault('inter_token_ms', []).extend(token_steps or [])
        span = sum(token_steps) if token_steps else None
        add('generation_tokens_per_s', (n - 1) * 1000 / span if span else None)
        runs = s['pl_runs']
        require(runs is None or isinstance(runs, list) and bool(runs), 'pl_runs must be null or nonempty')
        if doc['evidence'] == 'isa':
            require(runs is None, 'ISA has no hardware cycles/counters; use null pl_runs')
        if doc['evidence'] == 'board':
            require(runs is not None, 'successful board request requires PL completion records')
        if runs:
            pl_request_n += 1
        add('pl_request_total_ms', sum(r['cycles'] for r in runs) / c['clock_khz']
            if runs and c['clock_khz'] else None)
        for run in runs or []:
            nonempty(run['run_id'], 'run_id')
            require(run['run_id'] not in run_ids, 'duplicate run_id')
            run_ids.add(run['run_id'])
            require(run['phase'] in ('prefill', 'decode'), 'invalid PL phase')
            require(all(run['completion'][k] is True for k in ('halted', 'wr_idle', 'output_visible')),
                    'successful run requires HALTED, WR_IDLE and output visibility')
            number(run['cycles'], 'cycles', integer=True)
            device_ms = run['cycles'] / c['clock_khz'] if c['clock_khz'] else None
            delta = counter_delta(run['counters']) if run['counters'] is not None else None
            add('pl_' + run['phase'] + '_ms', device_ms)
            row = {'request_id': s['request_id'], 'run_id': run['run_id'], 'phase': run['phase'],
                   'device_ms': device_ms, 'cycles': run['cycles'], 'counter_delta': delta,
                   'counter_scope': run['counters']['scope'] if delta else None,
                   'window_ms': delta['UPTIME'] / c['clock_khz'] if delta and c['clock_khz'] else None,
                   'utilization': {k: delta[k] / delta['UPTIME'] for k in BUSY if k in delta} if delta else None}
            if delta:
                beat = run['counters']['dram_beat_bytes']
                row['dram_read_bytes'] = delta['DRAM_RD'] * beat if 'DRAM_RD' in delta else None
                row['dram_write_bytes'] = delta['DRAM_WR'] * beat if 'DRAM_WR' in delta else None
                for direction in ('read', 'write'):
                    b = row['dram_' + direction + '_bytes']
                    row['dram_' + direction + '_Bps'] = b * 1000 / row['window_ms'] if b is not None and row['window_ms'] else None
            run_rows.append(row)
        e = s['experts']
        if e is not None:
            for k in expert_sums:
                number(e[k], 'experts.' + k, integer=k != 'wait_ms')
            require(e['hits'] + e['misses'] == e['lookups'], 'hits + misses != lookups')
            expert_n += 1
            for k in expert_sums:
                expert_sums[k] += e[k]
        ts = s['transfers']
        require(ts is None or isinstance(ts, list), 'transfers must be null or list')
        for transfer in ts or []:
            require(transfer['path'] in ('pc_ps', 'ps_pl'), 'invalid transfer path')
            require(transfer['direction'] in ('read', 'write'), 'invalid transfer direction')
            number(transfer['bytes'], 'transfer bytes', integer=True)
            number(transfer['elapsed_ms'], 'transfer elapsed_ms', positive=True)
            transfers.append(transfer)
        add('transfer_observed', 1 if ts is not None else None)
    require(good > 0, 'no successful non-warmup request')
    for key in ('pl_prefill_ms', 'pl_decode_ms'):
        totals.setdefault(key, 0)
    link = {}
    for path in ('pc_ps', 'ps_pl'):
        for direction in ('read', 'write'):
            rows = [x for x in transfers if x['path'] == path and x['direction'] == direction]
            b, ms = sum(x['bytes'] for x in rows), sum(x['elapsed_ms'] for x in rows)
            link[path + '_' + direction] = {'n': len(rows), 'bytes': b if rows else None,
                                          'service_ms': ms if rows else None,
                                          'service_Bps': b * 1000 / ms if ms else None}
    return {'condition': c, 'evidence': doc['evidence'], 'provenance': doc['provenance'],
            'requests': {'total': len(samples), 'included': good, 'excluded': excluded},
            'output_tokens': generated,
            'metrics': {k: stats(metrics.get(k, []), n) for k, n in totals.items()},
            'experts': {'n': expert_n, 'missing': good - expert_n,
                        'totals': expert_sums if expert_n else None,
                        'hit_rate': expert_sums['hits'] / expert_sums['lookups'] if expert_sums['lookups'] else None},
            'links': link, 'pl_runs': run_rows, 'pl_request_coverage': {'n': pl_request_n, 'missing': good - pl_request_n},
            'notes': ['P95 with fewer than 20 samples is weak tail evidence.',
                      'PL run statistics are per RUN; chunked prefill is not a whole-request latency.',
                      'Link service throughput is not concurrent end-to-end throughput.']}


def compare(left, right, vary=()):
    require(len(set(vary)) == len(vary) and set(vary) <= set(VARY), 'invalid vary fields')
    require(left['evidence'] == right['evidence'], 'cannot compare different evidence kinds')
    a, b = dict(left['condition']), dict(right['condition'])
    changes = {k: {'before': a.pop(k), 'after': b.pop(k)} for k in vary}
    require(a == b, 'conditions differ outside --vary; refuse comparison')
    result = {}
    for key in sorted(left['metrics'].keys() | right['metrics'].keys()):
        x, y = left['metrics'].get(key), right['metrics'].get(key)
        valid = x and y and x['n'] and y['n'] and not x['missing'] and not y['missing']
        if key.startswith('pl_'):
            valid = valid and not left['pl_request_coverage']['missing'] and not right['pl_request_coverage']['missing']
        result[key] = {'before': x, 'after': y,
                       'mean_delta': y['mean'] - x['mean'] if valid else None,
                       'mean_change_pct': (y['mean'] / x['mean'] - 1) * 100 if valid and x['mean'] else None,
                       'reason': None if valid else 'missing or incomplete coverage'}
    def difference(x, y, covered):
        return {'before': x, 'after': y, 'delta': y - x if covered and x is not None and y is not None else None}
    links_complete = all(s['metrics']['transfer_observed']['missing'] == 0 for s in (left, right))
    links = {k: difference(left['links'][k]['service_Bps'], right['links'][k]['service_Bps'], links_complete)
             for k in left['links']}
    experts_complete = not left['experts']['missing'] and not right['experts']['missing']
    experts = {'hit_rate': difference(left['experts']['hit_rate'], right['experts']['hit_rate'], experts_complete)}
    for k in ('lookups', 'hits', 'misses', 'refill_bytes', 'wait_ms'):
        x, y = left['experts']['totals'], right['experts']['totals']
        experts[k] = difference(x[k] if x else None, y[k] if y else None, experts_complete)
    return {'declared_variables': changes, 'metrics': result, 'link_service_Bps': links, 'experts': experts,
            'note': 'Negative time delta means less time; no speedup verdict or quality gate.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', nargs='+', type=Path, help='one report, or baseline then candidate')
    parser.add_argument('--vary', action='append', choices=VARY, default=[])
    parser.add_argument('--output', type=Path, help='new directory only; never overwrites')
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out = args.output or ROOT / 'output' / 'observability' / stamp
    out.mkdir(parents=True, exist_ok=False)
    report = {'kind': 'observability-summary', 'created_utc': stamp, 'passed': False,
              'meaning': 'passed means schema/statistics validation only, not hardware or model acceptance',
              'python': platform.python_version(), 'inputs': [],
              'tool_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    code = 1
    try:
        require(len(args.inputs) in (1, 2), 'expected one or two input reports')
        require(len(args.inputs) == 2 or not args.vary, '--vary requires two inputs')
        summaries = []
        for path in args.inputs:
            raw = path.read_bytes()
            report['inputs'].append({'path': str(path.resolve()), 'sha256': hashlib.sha256(raw).hexdigest()})
            doc = json.loads(raw.decode('utf-8-sig'), parse_constant=lambda x: (_ for _ in ()).throw(ValueError('non-finite JSON: ' + x)))
            summaries.append(summarize(doc))
        report['summaries'] = summaries
        if len(summaries) == 2:
            report['comparison'] = compare(*summaries, args.vary)
        report['passed'], code = True, 0
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError) as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps({'passed': report['passed'], 'report': str((out / 'report.json').resolve())}, ensure_ascii=False))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
