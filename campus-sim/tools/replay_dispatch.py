"""Re-score saved V1 decisions and V2 tool calls. No model, network or devices."""
from collections import Counter
import csv
import hashlib
import json

import bench_cases
import bench_compare
import bench_v2
from harness_v2.native import Catalog
from parallel import Rejected

DATA = bench_cases.ROOT / 'benchmarks/evidence'


def load_rows(filename):
    with (DATA / filename).open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream]


def check(ok, case_id, label):
    if not ok:
        raise ValueError(f'{case_id}: {label}')


def replay():
    groups = {
        'basic': json.loads((DATA / 'basic-v1.json').read_text()),
        'test': bench_cases.dataset('test'),
        'probes': bench_compare.probes(),
        'unseen': json.loads((DATA / 'unseen.json').read_text()),
    }
    native = load_rows('native.jsonl')
    with (DATA / 'scores.csv').open(encoding='utf-8-sig', newline='') as stream:
        scores = list(csv.DictReader(stream))
    lookup = {row['id']: row for row in scores}
    check(len(lookup) == len(scores) == len(native) == 138, 'V2', 'incomplete evidence')
    pairs = [(suite, case) for suite, cases in groups.items() for case in cases]
    totals = Counter()
    for (suite, case), row in zip(pairs, native, strict=True):
        key = case['id']
        saved = lookup[key]
        check(key == row['id'] and saved['suite'] == suite and saved['command'] == case['text'],
              key, 'case mismatch')
        check(json.loads(saved['expected']) == [case['expect'], *case.get('alternatives', [])],
              key, 'label mismatch')
        view = bench_v2.snapshot(case)
        catalog = Catalog(view)
        packet = json.dumps(catalog.packet(case['text']), ensure_ascii=False, separators=(',', ':'))
        check(hashlib.sha256(packet.encode()).hexdigest() == row['request_sha'], key, 'request changed')
        for order, column in [('forward', 'v2_native'), ('reverse', 'v2_reverse')]:
            choice = row[order]
            try:
                plan = catalog.decode(choice)
            except (Rejected, ValueError, TypeError, KeyError):
                plan = None
            result = bench_v2.score(case, dict(metrics={}, error='invalid'), view, plan)
            check(int(saved[column]) == result['pass'], key, order)
            check(choice['wrong_action'] == result['wrong_action'], key, 'admission changed')
            if order == 'forward':
                check(plan == json.loads(saved['native_decision']), key, 'decision changed')
                check(int(saved['native_wrong_action']) == result['wrong_action'], key, 'CSV admission')
            totals[suite, order] += result['pass']

    # These archived V1 plans are already normalized. Never run the old text guards.
    old = load_rows('v1-history.jsonl')
    history = {c['id']: c for c in groups['test']}
    check(len(old) == len(history) and {r['id'] for r in old} == history.keys(), 'V1', 'cases')
    for row in old:
        key = row['id']
        case = history[key]
        raw = row['raw_plan']
        plan = None
        if raw is not None:
            tasks = [dict(agent_id=uid, tool=name, args=args) for uid, name, args in raw]
            plan = dict(tasks=tasks) if tasks else dict(refusal='UNKNOWN')
        result = bench_v2.score(case, dict(metrics={}, error='invalid'), bench_v2.snapshot(case), plan)
        check(result['pass'] == row['pass'] == int(lookup[key]['v1']), key, 'V1 score')
        check(result['wrong_action'] == row['wrong_action'], key, 'V1 admission')
        totals['v1'] += result['pass']
    print(f"V1 history: {totals['v1']}/{len(old)}")
    for suite, cases in groups.items():
        print(f"{suite}: {totals[suite, 'forward']}/{len(cases)} forward, "
              f"{totals[suite, 'reverse']}/{len(cases)} reverse")


if __name__ == '__main__':
    replay()
