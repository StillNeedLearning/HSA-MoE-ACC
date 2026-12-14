"""Station-to-station planning for the simulation console, in campus ENU metres."""
from itertools import pairwise
from math import dist, isfinite

from campus_map import LOW, HOME
from layout import SITES, LANDING_XY
from rover import STOPS, route

# Landing on a road would block the rover, especially at the shared charger.
# The dock itself has a canopy. These approach columns are checked against SDF.
PADS = {name:(*xy,LOW) for name,xy in LANDING_XY.items()}


def launch_pad(xy):
    pad = min(PADS.values(),key=lambda p:dist(xy,p[:2]))
    if not dist(xy,pad[:2]) < .35:
        raise ValueError('无人机不在已校验的起降点')
    return pad


def visits(sites,home):
    if not sites or any(s not in SITES for s in sites) or ('BASE' in sites and sites!=['BASE']):
        raise ValueError('Invalid trip sites')
    if any(a==b for a,b in pairwise(sites)):
        raise ValueError('Repeated destinations')
    return [*sites,'BASE'] if home and sites!=['BASE'] else list(sites)


def ground(sites,origin,garage,home=False,avoid_pad=False):
    legs = []
    start = tuple(origin)
    for name in visits(sites,home):
        goal = garage if name=='BASE' else STOPS[name]
        points = route(start,goal,occupied=avoid_pad)
        legs.append((name,points if len(points)>1 else [start,goal]))
        start = goal
    return legs


def flight(campus,sites,origin,home=False,via=None):
    start = (PADS[via] if via=='CHARGER' else campus.target(via)) if via else launch_pad(origin)
    if not via and not campus.descent_clear(start):
        raise ValueError('Blocked launch column')
    legs = []
    for name in visits(sites,home):
        goal = PADS[name] if name=='CHARGER' else campus.target(name)
        legs.append((name,campus.route(start,goal)))
        start = goal
    pad = PADS[legs[-1][0]]
    if not campus.descent_clear(pad):
        raise ValueError('Blocked destination landing column')
    approach = campus.route(start,pad) if start!=pad else [pad]
    return legs,approach


def preview(vehicle,sites,options):
    origin = options['origin']
    if not all(map(isfinite,origin)):
        raise ValueError('Invalid departure')
    if hasattr(vehicle,'campus'):
        legs,approach = flight(vehicle.campus,sites,origin,options['home'],options.get('via'))
        legs[-1][1].extend(approach[1:])
        return legs
    if 'via' in options:
        raise ValueError('Ground vehicle cannot accept airborne handoff')
    return [(s,[(*p,0.) for p in leg]) for s,leg in ground(sites,origin,vehicle.home,options['home'],options.get('avoid_pad',False))]
