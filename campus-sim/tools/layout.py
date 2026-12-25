"""Validated, process-wide configuration for the local simulation (ENU metres)."""
from itertools import pairwise
import json
from math import isfinite
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = ROOT / 'maps/campus_small/map.json'


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError('Duplicate map field or identifier')
    return result


def _require(ok, field):
    if not ok:
        raise ValueError(f'Invalid map field {field}')


def _numbers(values, count, field):
    _require(isinstance(values, list) and len(values) == count and
             all(type(v) in (float, int) and isfinite(v) for v in values), field)
    return values


def _validate(data):
    _require(type(data['version']) is int and data['version'] == 1 and
             re.fullmatch(r'[A-Za-z0-9_-]+\.sdf', data['world']), 'version/world')
    ground = _numbers(data['ground_size_m'], 3, 'ground_size_m')
    flight = data['flight']
    limits = _numbers(flight['limit_xy_m'], 2, 'limit_xy_m')
    step, = _numbers([flight['grid_m']], 1, 'grid_m')
    low, high = _numbers(flight['altitude_m'], 2, 'altitude_m')
    _require(ground[2] > 0 and all(0 < lim <= size/2 for lim, size in zip(limits, ground)), 'flight limits')
    _require(step > 0 and 0 < low <= high and low % step == high % step == 0, 'flight grid')
    heights = flight['target_heights_m']
    _require(heights and all(low <= z <= high and z % step == 0
                             for z in _numbers(heights, len(heights), 'target_heights_m')), 'target_heights_m')

    def xy(values, field, grid=False):
        point = _numbers(values, 2, field)
        bounds = limits if grid else (ground[0]/2, ground[1]/2)
        _require(all(abs(v) <= lim for v, lim in zip(point, bounds)), field)
        _require(not grid or all(v % step == 0 for v in point), field)
        return tuple(point)

    sites, names, pads = data['sites'], data['names'], data['landing_xy']
    _require(sites.keys() == pads.keys() == names.keys() and
             sites['BASE']['kind'] == 'base' and sites['CHARGER']['kind'] == 'charger', 'sites')
    destinations = set(sites) - {'BASE'}
    order = data['recognition_order']
    _require(len(order) == len(destinations) and set(order) == destinations, 'recognition_order')
    inspect = data['inspection_sites']
    _require(isinstance(inspect, list) and inspect and len(inspect) == len(set(inspect))
             and set(inspect) <= destinations, 'inspection_sites')
    labels = [n.replace(' ', '') for n in names.values()] + list(data['aliases'])
    _require(all(re.fullmatch(r'\w+', s) for s in labels) and
             len(set(labels) | set(sites)) == len(labels) + len(sites) and
             set(data['aliases'].values()) <= destinations, 'names/aliases')
    for uid, site in sites.items():
        _require(re.fullmatch(r'[A-Z][A-Z0-9_]*', uid) and site['kind'], uid)
        xy(site['xy'], uid, True)
        xy(pads[uid], uid, True)
    _require(pads['BASE'] == sites['BASE']['xy'], 'base landing')
    _require(data['initial_inventory'], 'initial_inventory')
    for uid, item in data['initial_inventory'].items():
        _require(re.fullmatch(r'[A-Z][A-Z0-9_]*', uid) and item['site'] in destinations and
                 isinstance(item['label'], str) and item['label'].strip() and
                 _numbers([item['kg']], 1, uid)[0] > 0, uid)
    for name, block in data['blocks'].items():
        _, _, w, h = _numbers(block, 4, name)
        _require(w > 0 and h > 0, name)
    _require(isinstance(data['no_fly'], list), 'no_fly')
    for zone in data['no_fly']:
        _require(isinstance(zone['name'], str) and zone['name'].strip(), 'no_fly name')
        lo, hi = (xy(zone[k], zone['name']) for k in ('min_xy', 'max_xy'))
        _require(all(a < b for a, b in zip(lo, hi)), zone['name'])

    # Road junctions must be explicit vertices, as in rover.edges().
    graph = {}
    for road in data['roads']:
        points = [xy(p, 'roads') for p in road]
        _require(len(points) > 1, 'roads')
        for a, b in pairwise(points):
            _require(a != b, 'zero length road')
            graph.setdefault(a, set()).add(b)
            graph.setdefault(b, set()).add(a)
    seen, todo = set(), [tuple(sites['BASE']['xy'])]
    _require(todo[0] in graph, 'base road')
    while todo:
        point = todo.pop()
        if point not in seen:
            seen.add(point)
            todo.extend(graph[point])
    _require(seen == graph.keys() and all(tuple(s['xy']) in seen for s in sites.values()), 'road connectivity')
    rim = [xy(p, 'pad_bypass') for p in data['pad_bypass']]
    _require(len(set(rim)) == len(rim) == 8, 'pad_bypass')


def load_map(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=_unique)
    try:
        _validate(data)
    except (AttributeError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError(f'Invalid map structure in {path}: {exc}') from exc
    return data


# Preserve the original APIs and insertion order, including the tool enum order.
MAP = load_map(MAP_PATH)
WORLD = ROOT / 'worlds' / MAP['world']
GROUND_SIZE = tuple(MAP['ground_size_m'])
FLIGHT = MAP['flight']
SITES = {k: tuple(v['xy']) for k, v in MAP['sites'].items()}
BLOCKS = {k: tuple(v) for k, v in MAP['blocks'].items()}
ROADS = [list(map(tuple, road)) for road in MAP['roads']]
RIM = list(map(tuple, MAP['pad_bypass']))
NO_FLY = MAP['no_fly']
LANDING_XY = {k: tuple(v) for k, v in MAP['landing_xy'].items()}
INVENTORY = {k: (v['label'], v['kg'], v['site']) for k, v in MAP['initial_inventory'].items()}
POINTS = MAP['inspection_sites']
NAMES = MAP['names']
ALIASES = {v.replace(' ', ''): k for k, v in NAMES.items() if k != 'BASE'}
ALIASES.update(MAP['aliases'])
LABELS = {label: site for uid in MAP['recognition_order'] for label, site in ALIASES.items() if site == uid}
ALIASES.update({k: k for k in SITES if k != 'BASE'})
