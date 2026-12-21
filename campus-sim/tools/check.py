"""Offline regression checks for the scene layout, dimensions and road clearance."""
from collections import defaultdict
from math import ceil, dist, hypot
from pathlib import Path
from xml.etree import ElementTree as ET
from layout import SITES, BLOCKS, ROADS
from rover import RIM

WORLD = Path(__file__).resolve().parents[1] / 'worlds' / 'campus.sdf'
STEP = .01


def values(node, path):
    return tuple(map(float, node.findtext(path).split()))


def main():
    world = ET.parse(WORLD).find('world')
    models = {m.get('name'): m for m in world.findall('model')}
    for name, xy in SITES.items():
        assert values(models[name], 'pose')[:2] == xy, name
    for name, block in BLOCKS.items():
        m = models[name]
        c = m.find("link/collision[@name='structure_collision']")
        assert values(c,'pose')[:2] == (0,0)
        assert values(m,'pose')[:2] + values(c,'geometry/box/size')[:2] == block, name
    for uri in world.iter('uri'):
        assert (WORLD.parent / uri.text).is_file(), uri.text
    for mat in (WORLD.parent/'assets').glob('*.mtl'):
        for line in mat.read_text().splitlines():
            if line.startswith('map_Kd '):
                assert (mat.parent / line.split()[1]).is_file()

    # Project boxes and cylinders onto XY. Also check the air column at each pad.
    obstacles = []
    for name,m in models.items():
        if name == 'ground':
            continue
        mx,my,mz,*r = values(m,'pose')
        assert not any(r), name
        for col in m.findall('link/collision'):
            x,y,z,*r = values(col,'pose')
            assert not any(r)
            if col.find('geometry/box') is not None:
                w,d,h = values(col,'geometry/box/size')
                rad = 0
            else:
                rad = float(col.findtext('geometry/cylinder/radius'))
                h = float(col.findtext('geometry/cylinder/length'))
                w = d = 0
            obstacles.append((mx+x,my+y,w/2,d/2,rad,mz+z-h/2,name+'/'+col.get('name')))

    def clearance(p, height):
        return min((hypot(max(0,abs(x-p[0])-a),max(0,abs(y-p[1])-b))-r, tag)
                   for x,y,a,b,r,z,tag in obstacles if z < height)

    edges = defaultdict(set)
    minimum = (float('inf'),)
    for road in [*ROADS, RIM+[RIM[0]]]:
        for a,b in zip(road, road[1:]):
            edges[a].add(b)
            edges[b].add(a)
            n = ceil(dist(a,b)/STEP)
            for i in range(n+1):
                p = tuple(x+(y-x)*i/n for x,y in zip(a,b))
                gap, tag = clearance(p,.7)
                minimum = min(minimum,(gap,tag,p))
    seen = set()
    stack = [SITES['BASE']]
    while stack:
        p = stack.pop()
        if p not in seen:
            seen.add(p)
            stack.extend(edges[p])
    assert set(SITES.values()) <= seen
    assert set(edges) == seen
    low,tag,pos = minimum
    print(f'8 connected sites. Nearest collision at {pos} is {tag}, {low:.3f} m away.')
    # Distance to obstacles can decrease by at most half the sampling step.
    assert low-STEP/2 >= .45
    for name,p in SITES.items():
        gap, tag = clearance(p,float('inf'))
        print(f'{name:10} vertical clearance radius {gap:.3f} m')
        assert gap >= .50, (name,tag)
    rover = values(world.find("frame[@name='rover_spawn']"),'pose')[:2]
    assert clearance(rover,.7)[0] > .45


if __name__ == '__main__':
    main()
