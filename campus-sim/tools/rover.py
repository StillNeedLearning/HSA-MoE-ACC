"""Road graph and motion interface for the campus skid-steer rover."""
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import pairwise
from math import atan2, cos, dist, isfinite, sin
from xml.etree import ElementTree as ET

from campus_map import WORLD
from layout import ROADS, SITES, RIM

HOME = tuple(map(float, ET.parse(WORLD).findtext("world/frame[@name='rover_spawn']/pose").split()[:2]))
STOPS = dict(SITES, BASE=HOME)
MAX_V, MAX_W = .72, 1.5
TOL = .065
PAD = SITES['BASE']


def projection(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    t = max(0., min(1., ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy)))
    return a[0]+dx*t, a[1]+dy*t


def edges():
    for road in ROADS:
        for a,b in pairwise(road):
            cuts = [p for p in (HOME,*RIM[::2]) if p not in (a,b)
                    and dist(p,projection(p,a,b)) < 1e-8]
            yield from pairwise([a,*sorted(cuts,key=lambda p:dist(a,p)),b])
    yield from pairwise(RIM+[RIM[0]])


EDGES = list(edges())


def pad_occupied(air, descending=False):
    """Use the rim if the aircraft occupies the centre or is about to land."""
    if air is None or not all(map(isfinite,air)):
        return True
    x,y,z = air
    return dist((x,y),PAD) < 1.5 and (z < 1.0 or descending)


def route(start, goal, *, occupied=False):
    edges = [edge for edge in EDGES if not occupied or PAD not in edge]
    graph = {}
    def add(a,b):
        graph.setdefault(a, set()).add(b)
        graph.setdefault(b, set()).add(a)
    for a,b in edges:
        add(a,b)
    if start not in graph:
        # Resume on the same road after a verified stop, never cut across a building.
        gap, foot, a, b = min((dist(start,p),p,a,b) for a,b in edges
                              for p in [projection(start,a,b)])
        if not isfinite(gap) or gap > .16:
            raise ValueError('Vehicle is outside the road corridor')
        add(start, foot)
        add(foot, a)
        add(foot, b)
    q, cost, parent = [(0., start)], {start:0.}, {start:None}
    while q:
        _, node = heappop(q)
        if node == goal:
            path = []
            while node is not None:
                path.append(node)
                node = parent[node]
            return path[::-1]
        for nxt in graph[node]:
            new = cost[node] + dist(node,nxt)
            if new < cost.get(nxt, float('inf')):
                parent[nxt], cost[nxt] = node,new
                heappush(q, (new+dist(nxt,goal), nxt))
    raise ValueError('No connected ground route')


def plan(sites, start=HOME, *, home=HOME):
    if (not 1 <= len(sites) <= 16 or any(s not in STOPS or s == 'BASE' for s in sites)
            or any(a == b for a,b in pairwise(sites))):
        raise ValueError('Expected 1–16 valid destinations without adjacent repeats or BASE')
    result = []
    for name in [*sites, 'BASE']:
        goal = home if name == "BASE" else STOPS[name]
        path = route(start, goal)
        result.append((name,path))
        start = goal
    return result


@dataclass(frozen=True)
class Sample:
    xy: tuple
    yaw: float
    v: float
    w: float
    wheels: tuple | None = None

    def validate(self):
        if not all(map(isfinite, (*self.xy,self.yaw,self.v,self.w,*(self.wheels or ())))):
            raise RuntimeError('Non-finite telemetry')
        if min(dist(self.xy, projection(self.xy,a,b)) for a,b in EDGES) > .16:
            raise RuntimeError('Outside the permitted roadway')
        return self

    def stopped(self):
        return abs(self.v) < .024 and abs(self.w) < .055 and all(abs(r) < .25 for r in self.wheels or ())


def steering(s, target):
    dx,dy = target[0]-s.xy[0],target[1]-s.xy[1]
    err = atan2(dy,dx)-s.yaw
    err = atan2(sin(err), cos(err))
    angular = max(-MAX_W, min(MAX_W, 4.5*err))
    linear = min(MAX_V, 1.65*dist(s.xy,target)) if abs(err) < .22 else 0.
    return linear, angular


class DryPort:
    """Ideal unicycle for offline testing. No wheel measurements are synthesized."""
    def __init__(self, home=HOME):
        self.s = Sample(home,0.,0.,0.)

    def sample(self):
        return self.s.validate()

    def velocity(self, v, w):
        x,y = self.s.xy
        yaw = self.s.yaw+w*.08
        self.s = Sample((x+v*cos(yaw)*.08,y+v*sin(yaw)*.08),yaw,v,w)
