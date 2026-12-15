"""Verify the December 14 packet hashes, decisions, scores and request timing offline."""
from collections import Counter, defaultdict
from contextlib import contextmanager
import csv
from functools import lru_cache
import hashlib
import json
from math import ceil
from pathlib import Path
from statistics import median
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'tools'))

import bench_cases
import bench_compare
import bench_v2
from harness_v2 import native
from layout import SITES
from parallel import Rejected
from candidate import Candidate
from screening import variant


def read(name):
    return json.loads((HERE / name).read_text(encoding='utf-8'))


def table(name):
    with (HERE / name).open(encoding='utf-8', newline='') as stream:
        yield from csv.DictReader(stream)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def build_cases():
    sources = [read('../evidence/basic-v1.json'), read('../evidence/unseen.json'),
               bench_cases.dataset('dev'), bench_cases.dataset('test'), bench_compare.probes(),
               read('holdout.json'), *read('diagnostics.json').values()]
    cases = {}
    for group in sources:
        for case in group:
            check(case['id'] not in cases, case['id'])
            cases[case['id']] = case
    return cases


class ClosedRoutes(Candidate):
    """Keep the candidate context, restore the original route enum."""
    packet = native.Catalog.packet


class IndexedMap(Candidate):
    @staticmethod
    def _context(view, names):
        stable, state = Candidate._context(view, names)
        lines = stable.splitlines()
        places = {native.PLACES[k]: xy for k, xy in SITES.items() if k != 'BASE'}
        places[native.PLACES['BASE']] = {
            label: view.links[uid][2].get('home_m', [0, 0])[:2] for uid, label in names.items()
        }
        lines[1] = '地标和坐标(东,北)：' + json.dumps(places, ensure_ascii=False, separators=(',', ':'))
        for i in range(2, len(lines)):
            lines[i] = lines[i].rsplit(' 基地=', 1)[0]
        return '\n'.join(lines), state


@lru_cache(None)
def adapter(name):
    special = {'candidate': Candidate, 'indexed': IndexedMap, 'enum': ClosedRoutes}
    return special[name] if name in special else variant(name)


@contextmanager
def labels(mapping):
    if not mapping:
        yield
        return
    reverse = {v: k for k, v in mapping.items()}
    check(len(reverse) == len(mapping), 'duplicate map labels')
    with patch.dict(native.PLACES, mapping, clear=True), patch.dict(native.CODES, reverse, clear=True):
        yield


def decode(catalog, record):
    # Non-command prose is represented by a marker. Only an exact UNKNOWN can decline.
    content = {'empty': '', 'UNKNOWN': 'UNKNOWN', 'other': 'unrecognized'}[record['reply_kind']]
    calls = [dict(type=t, function=f) for t, f in
             zip(record['call_types'], record['functions'], strict=True)]
    choice = dict(finish_reason=record['finish'], message=dict(tool_calls=calls, content=content))
    try:
        return catalog.decode(choice)
    except (Rejected, AttributeError, KeyError, ValueError, TypeError):
        return None


def verify(record, case, maps):
    tag = (record['run'], record['suite'], case['id'])
    method = record['run'].split('/')[-1]
    with labels(maps.get(record['suite'])):
        snapshot = bench_v2.snapshot(case)
        catalog = adapter(method)(snapshot)
        payload = json.dumps(catalog.packet(case['text']), ensure_ascii=False, separators=(',', ':'))
        check(hashlib.sha256(payload.encode()).hexdigest() == record['request_sha'], (tag, 'packet'))
        if 'reply_kind' in record:
            check(decode(catalog, record) == record['decision'], (tag, 'decoded plan'))
        result = bench_v2.score(case, dict(metrics={}, error='invalid'), snapshot, record['decision'])
        for field in ('pass', 'wrong_action'):
            check(result[field] == record[field], (tag, field))


def main():
    settings = read('settings.json')
    for field, name in [('candidate', 'candidate.py'), ('interface', 'screening.py'),
                        ('holdout', 'holdout.json')]:
        digest = hashlib.sha256((HERE / name).read_bytes().replace(b'\r\n', b'\n')).hexdigest()
        check(digest == settings[field], name)
    cases = build_cases()
    seen = set()
    redecoded = 0
    scores = defaultdict(Counter)
    times = defaultdict(list)
    for part, expected in settings['counts'].items():
        path = HERE / 'records' / (part + '.jsonl')
        with path.open(encoding='utf-8') as stream:
            count = 0
            for line in stream:
                r = json.loads(line)
                run, suite, uid = r['run'], r['suite'], r['id']
                key = run, suite, uid
                check(key not in seen, ('duplicate', key))
                seen.add(key)
                verify(r, cases[uid], settings['maps'])
                count += 1
                redecoded += int('reply_kind' in r)
                scores[run, suite].update(n=1, correct=int(r['pass']), wrong=int(r['wrong_action']))
                times[run].append(r['metrics']['elapsed_ms'])
        check(count == expected, (part, count))
    summary = {(r['run'], r['suite']): r for r in table('summary.csv')}
    check(summary.keys() == {k for k in scores if k[1] != 'base'}, 'suite inventory')
    for key, row in summary.items():
        for field in ('n', 'correct', 'wrong'):
            check(scores[key][field] == int(row[field]), (key, field))
    for row in table('timing.csv'):
        run = row['run'] + '/' + row['method']
        first, *rest = times[run]
        p95 = sorted(rest)[ceil(.95 * len(rest)) - 1]
        for field, value in [('first_ms', first), ('n_later', len(rest)),
                             ('p50_ms', median(rest)), ('p95_ms', p95)]:
            check(value == float(row[field]), (run, field))
    print(f'Checked {len(seen)} packets and decisions, including {redecoded} re-decoded replies.')
    for key, totals in scores.items():
        if key[0].split('/')[0] in ('blind', 'flip', 'regression', 'backtest', 'base'):
            print('/'.join(key), '{correct}/{n}, wrong admissions {wrong}'.format(**totals))


if __name__ == '__main__':
    main()
