"""Conservative two-vehicle validation and trace measurements for the campus simulation."""
import csv
import json
from itertools import pairwise
from math import dist, isfinite
import re

from campus_map import LOW, HIGH
from layout import LABELS
from rover import projection

PARALLEL = re.compile(r'与此同时|同时|并行|一边|一起出发|同步执行|同步让|at the same time|in parallel',re.I)
AIR = re.compile(r'无人机|升空|空中|起飞|高空|悬停|飞到|飞去|上空|屋顶|飞往|航拍|\b(?:fly|drone|hover)\b',re.I)
GROUND = re.compile(r'小车|地面车|开车|行驶|沿道路|沿公路|沿路|地面巡|\b(?:rover|drive)\b',re.I)
SITE = re.compile('|'.join([*LABELS,*LABELS.values()]),re.I)


class Rejected(Exception):
    """Safe diagnostic without raw API messages or secrets."""


def require(ok, message):
    if not ok:
        raise Rejected(message)


def validate_pair(text, plan):
    """Verify explicit assignment and order. Never invent actions from the input text."""
    parts = [p.strip(' ，,。；;') for p in PARALLEL.split(text) if p.strip(' ，,。；;')]
    require(PARALLEL.search(text) and len(parts)==2,'并行任务需要两个明确的分句')
    seen = set()
    for part in parts:
        kinds = [name for name,pattern in [('fly',AIR),('drive',GROUND)] if pattern.search(part)]
        require(len(kinds)==1 and kinds[0] not in seen,'分句中设备不明确或与能力冲突')
        action = kinds[0]
        seen.add(action)
        tokens = SITE.findall(re.sub(r'\s+','',part.upper()))
        sites = [LABELS.get(token,token) for token in tokens]
        require(sites and sites==plan[action], '并行派单的设备、目的地或顺序与指令不一致')


def segment_gap(a,b,c,d):
    """Minimum horizontal distance, including crossings between waypoints."""
    def side(u,v,w):
        return (v[0]-u[0])*(w[1]-u[1])-(v[1]-u[1])*(w[0]-u[0])
    if side(a,b,c)*side(a,b,d)<0 and side(c,d,a)*side(c,d,b)<0:
        return 0.
    def gap(p,u,v):
        return dist(p,u if u==v else projection(p,u,v))
    return min(gap(a,c,d),gap(b,c,d),gap(c,a,b),gap(d,a,b))


def route_gap(air,ground):
    """Report projected overlap. Cruise and ground traffic use separate heights."""
    def segments(legs, flying):
        points = [p for leg in legs for p in leg['points_m']]
        require(len(points)>1 and all(len(p)==3 and all(map(isfinite,p)) for p in points),
                '路线缺少有效坐标')
        require(all(LOW <= z <= HIGH if flying else z == 0 for _,_,z in points),
                '路线高度与设备不符')
        return list(pairwise([tuple(p[:2]) for p in points]))
    flight,road = segments(air,True),segments(ground,False)
    return min(segment_gap(a,b,c,d) for a,b in flight for c,d in road)


def moving_intervals(air_rows, ground_rows):
    """Yield intervals with movement at both ends. Never interpolate over a telemetry gap."""
    def spans(rows, moving):
        for a,b in pairwise(rows):
            start,end = float(a['time']),float(b['time'])
            if 0<end-start<=.30 and moving(a) and moving(b):
                yield start,end
    air = list(spans(air_rows,lambda r:r['in_air']=='True' and float(r['speed_m_s'])>.15))
    ground = list(spans(ground_rows,lambda r:abs(float(r['v']))>.15))
    i = j = 0
    while i<len(air) and j<len(ground):
        a,b = air[i]
        c,d = ground[j]
        if min(b,d)>max(a,c):
            yield max(a,c),min(b,d)
        if b<=d:
            i += 1
        else:
            j += 1


def moving_overlap(air_rows, ground_rows):
    return round(sum(b-a for a,b in moving_intervals(air_rows,ground_rows)),3)


def measure(logs, receipts):
    paths = {}
    for action,task in receipts.items():
        task_id = task['task_id']
        pattern = 'navigation-*.json' if action=='fly' else f'rover-sitl-{task_id}.json'
        for path in sorted(logs.glob(pattern),reverse=True):
            if json.loads(path.read_text()).get('task_id')==task_id:
                paths[action] = path.with_suffix('.csv')
                break
        require(action in paths,'没有找到对应的运动轨迹')
    with paths['fly'].open() as air, paths['drive'].open() as ground:
        overlap = moving_overlap(csv.DictReader(air),csv.DictReader(ground))
    return dict(moving_overlap_s=overlap,traces={k:v.name for k,v in paths.items()})
