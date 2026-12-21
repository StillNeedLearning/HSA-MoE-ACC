"""Static 3-D routing for the campus SDF, in metres east/north/up."""
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import product, pairwise
from math import dist, isfinite
from xml.etree import ElementTree as ET

from layout import SITES, NO_FLY, WORLD, FLIGHT, GROUND_SIZE, LANDING_XY, BLOCKS

STEP = FLIGHT['grid_m']
LOW, HIGH = FLIGHT['altitude_m']
LIMIT_X, LIMIT_Y = FLIGHT['limit_xy_m']
HOME = (*LANDING_XY['BASE'], LOW)
# The reference point is by the landing gear. Include rotors and tracking reserve.
PLAN_PAD = (.85, .85, .72)
TRACE_PAD = (.48, .48, .42)
MOVES = [v for v in product((-STEP, 0., STEP), repeat=3) if any(v)]


@dataclass(frozen=True)
class Box:
    name: str
    lo: tuple
    hi: tuple

    def expand(self, margin):
        return Box(self.name, tuple(a-b for a,b in zip(self.lo, margin)),
                   tuple(a+b for a,b in zip(self.hi, margin)))

    def intersects(self, a, b):
        """Slab intersection over the closed segment. Grazing a face also counts."""
        enter, leave = 0., 1.
        for start, end, lo, hi in zip(a, b, self.lo, self.hi):
            if max(start, end) < lo or min(start, end) > hi:
                return False
            if start != end:
                t, u = (lo-start)/(end-start), (hi-start)/(end-start)
                enter, leave = max(enter, min(t, u)), min(leave, max(t, u))
                if enter > leave:
                    return False
        return True

    def distance(self, point):
        return dist(point, tuple(min(max(x, a), b) for x,a,b in zip(point, self.lo, self.hi)))


def pose(node):
    p = node.find('pose')
    if p is None:
        return (0., 0., 0.)
    values = tuple(map(float, p.text.split()))
    if p.attrib or len(values) != 6 or any(values[3:]) or not all(map(isfinite, values)):
        raise ValueError(f'Unsupported pose in {node.get("name")}')
    return values[:3]


def read_world(path):
    world = ET.parse(path).find('world')
    # The moving ground vehicle isn't a static obstacle.
    includes = world.findall('.//include')
    if len(includes) > 1 or any(i.findtext('uri') != 'rover/model.sdf' or
                               i.findtext('name') != 'rover_01' for i in includes) or world.findall('model/model'):
        raise ValueError('Only flat campus models are supported')
    sites, boxes, footprints = {}, [], {}
    floor_found = False
    for model in world.findall('model'):
        name = model.get('name')
        center = pose(model)
        if name in SITES:
            if center[:2] != SITES[name] or name in sites:
                raise ValueError(f'Landmark mismatch: {name}')
            sites[name] = center[:2]
        for link in model.findall('link'):
            for col in link.findall('collision'):
                tag = f"{name}/{col.get('name')}"
                xyz = tuple(map(sum, zip(center, pose(link), pose(col))))
                geo = col.find('geometry')
                if geo.find('box') is not None:
                    size = tuple(map(float, geo.findtext('box/size').split()))
                elif geo.find('cylinder') is not None:
                    # Enclose cylinders with boxes so no arc can be cut by a diagonal.
                    d = 2 * float(geo.findtext('cylinder/radius'))
                    size = (d, d, float(geo.findtext('cylinder/length')))
                else:
                    raise ValueError(f'Unsupported collision: {tag}')
                if len(size) != 3 or not all(isfinite(s) and s > 0 for s in size):
                    raise ValueError(f'Invalid dimensions: {tag}')
                if tag == 'ground/floor_collision':
                    if floor_found or xyz != (0, 0, -GROUND_SIZE[2]/2) or size != GROUND_SIZE:
                        raise ValueError('Ground mismatch')
                    floor_found = True
                    continue
                if name in BLOCKS and col.get('name') == 'structure_collision':
                    if name in footprints:
                        raise ValueError(f'Duplicate block: {name}')
                    footprints[name] = xyz[:2] + size[:2]
                boxes.append(Box(tag, tuple(x-s/2 for x,s in zip(xyz, size)),
                                 tuple(x+s/2 for x,s in zip(xyz, size))))
    if sites.keys() != SITES.keys() or not boxes or not floor_found or footprints != BLOCKS:
        raise ValueError('Incomplete campus')
    return sites, boxes


class Campus:
    def __init__(self, path=WORLD):
        self.sites, self.boxes = read_world(path)
        for zone in NO_FLY:
            self.boxes.append(Box(zone['name'],(*zone['min_xy'],0.),(*zone['max_xy'],HIGH+1)))
        self.padded = [box.expand(PLAN_PAD) for box in self.boxes]
        self.trace = [box.expand(TRACE_PAD) for box in self.boxes]
        self.nearby = {}

    @staticmethod
    def inside(p):
        return len(p) == 3 and abs(p[0]) <= LIMIT_X and abs(p[1]) <= LIMIT_Y and LOW <= p[2] <= HIGH

    def clear(self, a, b):
        return self.inside(a) and self.inside(b) and not any(o.intersects(a,b) for o in self.padded)

    def descent_clear(self, point):
        ground = (point[0], point[1], 0.)
        return not any(box.intersects(point, ground) for box in self.padded)

    def check_trace(self, a, b):
        for x,y,z in (a, b):
            if not (abs(x) <= LIMIT_X+.4 and abs(y) <= LIMIT_Y+.4 and -.12 <= z <= HIGH+.35):
                raise RuntimeError('Outside campus flight envelope')
        for box in self.trace:
            if box.intersects(a, b):
                raise RuntimeError(f'Trace too close to {box.name}')

    def target(self, name):
        if name not in self.sites:
            raise ValueError(f'Unknown campus site: {name}')
        if name == 'BASE':
            return HOME
        for z in FLIGHT['target_heights_m']:
            p = (*self.sites[name], z)
            if self.clear(p, p):
                return p
        raise ValueError(f'No clear approach: {name}')

    def neighbors(self, p):
        if p not in self.nearby:
            self.nearby[p] = [o for o in self.padded if all(l-STEP <= x <= h+STEP
                              for x,l,h in zip(p, o.lo, o.hi))]
        for dx,dy,dz in MOVES:
            q = (p[0]+dx, p[1]+dy, p[2]+dz)
            if self.inside(q) and not any(o.intersects(p,q) for o in self.nearby[p]):
                yield q, dist(p, q) + 1.25*abs(dz)

    def route(self, start, goal):
        for point in (start, goal):
            if not self.clear(point, point) or any(x % STEP for x in point):
                raise ValueError(f'Blocked, off grid or outside campus: {point}')
        if self.clear(start, goal):
            return [start, goal]
        parent, costs = {start: None}, {start: 0}
        queue = [(0, 0, start)]
        while queue:
            _, cost, p = heappop(queue)
            if cost > costs[p]:
                continue
            if p == goal:
                break
            for q, weight in self.neighbors(p):
                score = cost + weight
                if score < costs.get(q, float('inf')):
                    parent[q], costs[q] = p, score
                    heappush(queue, (score + dist(q, goal), score, q))
        else:
            raise ValueError(f'No route from {start} to {goal}')
        # The chain is reversed. Take the farthest unobstructed point at each turn.
        chain = []
        while p is not None:
            chain.append(p)
            p = parent[p]
        result = [start]
        while result[-1] != goal:
            result.append(next(q for q in chain if self.clear(result[-1], q)))
        return result

    def plan(self, names):
        if not names or len(names) > 16:
            raise ValueError('Expected 1 to 16 destinations')
        if any(a == b for a,b in pairwise(['BASE', *names])) or 'BASE' in names:
            raise ValueError('Specify distinct consecutive visits. Return to BASE is automatic')
        points = [self.target(name) for name in names]
        if not self.descent_clear(HOME):
            raise ValueError('Blocked launch column')
        return [(name, self.route(a, b)) for name, (a,b) in
                zip([*names, 'BASE'], pairwise([HOME, *points, HOME]))]
