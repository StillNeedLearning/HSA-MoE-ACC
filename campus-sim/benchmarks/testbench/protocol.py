"""Fixed inputs and scoring for the single campus dispatch testbench."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from bench_v2 import snapshot
from harness_v2.validation import authorize
from parallel import Rejected

ROOT = Path(__file__).resolve().parent


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def scene(c):
    view = snapshot(c)
    if 'onboard' in c:
        cargo, uid = c['onboard']
        item = next(i for i in view.cargo if i['id'] == cargo)
        item.update(site=None, carrier=uid)
        view.states[uid]['payload_kg'] = item['kg']
    return view


def plan(calls):
    if not calls:
        return {'refusal': 'UNKNOWN'}
    return {'tasks': [dict(agent_id=u, tool=t, args=a) for u, t, a in calls]}


def ordered(tasks):
    # Stable sort preserves each device's own step order.
    return sorted(tasks, key=lambda t: t['agent_id'])


def grade(c, decision):
    if decision is None:
        return 'parse'
    if decision == {'refusal': 'UNKNOWN'}:
        return 'refused' if not c['expect'] else 'false_refusal'
    try:
        actual = authorize(decision, scene(c))
    except Rejected:
        return 'blocked'
    for answer in [c['expect'], *c.get('alternatives', [])]:
        if answer and ordered(actual) == ordered(plan(answer)['tasks']):
            return 'good'
    return 'admitted'


def verify():
    lock = json.loads((ROOT / 'freeze.json').read_text())
    for name, expected in lock['sha256'].items():
        if sha256((ROOT / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f'冻结文件发生变化，拒绝评分: {name}')
    cases = json.loads((ROOT / 'cases.json').read_text())
    views = []
    count = 0
    for i, c in enumerate(cases, 1):
        if c['id'] != f'TB-{i:03}' or (not c['expect']) != bool(c.get('reason')):
            raise ValueError(c['id'])
        view = scene(c)
        views.append([view.states, {u: view.available(u) for u in view.states}])
        for answer in [c['expect'], *c.get('alternatives', [])]:
            if grade(c, plan(answer)) not in ('good', 'refused'):
                raise ValueError(f"标准答案未通过静态校验: {c['id']} {answer}")
            count += 1
    if len(cases) != 240 or digest(views) != lock['states']:
        raise ValueError('设备或库存快照漂移')
    print(f'{len(cases)} 题，{count} 个参考方案（含拒答）核验通过', dict(Counter(c['group'] for c in cases)))
    return cases
