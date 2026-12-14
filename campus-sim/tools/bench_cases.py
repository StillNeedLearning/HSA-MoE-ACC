"""Frozen benchmark data and scoring. No legacy model adapter or execution handles."""
import json
from datetime import datetime, timezone

import bench_common as bench

ROOT = bench.ROOT
OUT = ROOT/'benchmarks/overnight'
SUITE = ROOT/'benchmarks/dispatch-v2.json'
V2_SHA = '917cdb8c7d3e18d2bff4d07aff167ad91bd9aa1a73b0d02e6d87f3ad05e91f62'


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix+'.tmp')
    text = data if isinstance(data,str) else json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    tmp.write_text(text,encoding='utf-8')
    tmp.replace(path)


def dataset(split):
    if bench.digest(SUITE)!=V2_SHA:
        raise ValueError("Frozen suite changed")
    if split == 'legacy':
        return json.loads(bench.SUITE.read_text())['cases']
    if split not in ('dev','test'):
        raise ValueError(split)
    return [c for c in json.loads(SUITE.read_text())['cases'] if c['split']==split]


def grade(case,actual):
    if 'expect' not in case:
        return None
    return any(bench.score(plan,actual) for plan in [case['expect'],*case.get('alternatives',[])])
