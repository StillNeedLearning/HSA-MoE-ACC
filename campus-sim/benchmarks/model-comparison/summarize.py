"""Check the 192 saved records and recompute the comparison without generating tokens."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median
import sys

ROOT = Path(__file__).resolve().parent


def verify(row, case, rescore):
    decision = json.loads(row['decision'])
    if (row['id'] != case['id'] or row['group'] != case['group']
            or int(row['negative']) != int(not case['expect'])
            or int(row['parsed']) != int(decision is not None)):
        raise ValueError(f"case mismatch {row['run']} {row['id']}")
    if rescore:
        import bench_v2
        result = bench_v2.score(case, dict(metrics={}, error='invalid'),
                                bench_v2.snapshot(case), decision)
        if (int(row['correct']) != result['pass']
                or int(row['wrong_action']) != result['wrong_action']):
            raise ValueError(f"score mismatch {row['run']} {row['id']}")


def summarize(key, rows):
    later = rows[1:]
    times = sorted(int(r['elapsed_ms']) for r in later)
    p95 = times[math.ceil(.95 * len(times)) - 1]
    correct = sum(int(r['correct']) for r in rows)
    rejected = sum(int(r['correct']) for r in rows if int(r['negative']))
    admitted = sum(int(r['wrong_action']) for r in rows)
    invalid = sum(r['parsed'] == '0' for r in rows)
    cut = sum(r['finish'] == 'length' for r in rows)
    first = int(rows[0]['elapsed_ms'])
    tokens = [median(int(r[k]) for r in later)
              for k in ('prompt_tokens', 'recomputed_tokens', 'completion_tokens')]
    tps = median(float(r['decode_tps']) for r in later)
    print(key, correct, rejected, admitted, invalid, cut, first,
          median(times), p95, *tokens, f'{tps:.2f}', sep='\t')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rescore', action='store_true',
                        help='Recheck saved decisions with Harness V2 static validation')
    args = parser.parse_args()
    if args.rescore:
        sys.path.insert(0, str(ROOT.parents[1] / 'tools'))
    cfg = json.loads((ROOT / 'settings.json').read_text(encoding='utf-8'))
    suite = (ROOT.parent / 'evidence/basic-v1.json').read_bytes()
    if hashlib.sha256(suite).hexdigest() != cfg['suite_sha256']:
        raise ValueError('frozen suite changed')
    cases = json.loads(suite)
    with (ROOT / 'results.csv').open(newline='', encoding='utf-8') as stream:
        records = list(csv.DictReader(stream))
    if {r['run'] for r in records} != set(cfg['runs']):
        raise ValueError('configuration mismatch')
    print('run\tcorrect\trefused\twrong\tinvalid\tcut\tfirst_ms\tp50_ms\tp95_ms'
          '\tprompt\trecomputed\toutput\ttok/s')
    for key in cfg['runs']:
        rows = [r for r in records if r['run'] == key]
        for row, case in zip(rows, cases, strict=True):
            verify(row, case, args.rescore)
        summarize(key, rows)


if __name__ == '__main__':
    main()
