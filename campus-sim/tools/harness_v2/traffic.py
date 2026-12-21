"""Conservative route reservations and relative-motion checks in the simulator's ENU frame."""
from itertools import combinations, pairwise
from math import dist, isfinite
from campus_map import LOW, HIGH
from parallel import Rejected, require, segment_gap
from rover import HOME, pad_occupied

# Simulation envelopes in metres, including wheels/rotor span and tracking margin.
RADIUS = {False: .35, True: .41}
MARGIN = .12
LOOKAHEAD = .55


def clearance(air_a,air_b):
    return RADIUS[air_a]+RADIUS[air_b]+MARGIN


def minus(a,b):
    return tuple(x-y for x,y in zip(a,b,strict=True))


def dot(a,b):
    return sum(x*y for x,y in zip(a,b,strict=True))


def nearest(offset,velocity,limit):
    """Minimum norm of offset + t * velocity for t in [0,limit]."""
    speed2=dot(velocity,velocity)
    t=max(0.,min(limit,-dot(offset,velocity)/speed2)) if speed2 else 0.
    return dist(offset,tuple(-t*v for v in velocity))


def gap3(a,b,c,d):
    """Closest points on two finite 3D segments, including point and parallel cases."""
    u,v,w=minus(b,a),minus(d,c),minus(a,c)
    aa,bb,ab,aw,bw=dot(u,u),dot(v,v),dot(u,v),dot(u,w),dot(v,w)
    det=aa*bb-ab*ab
    if det>1e-12:
        s,t=(ab*bw-bb*aw)/det,(aa*bw-ab*aw)/det
        if 0<=s<=1 and 0<=t<=1:
            return dist(tuple(x+s*y for x,y in zip(a,u)),tuple(x+t*y for x,y in zip(c,v)))
    return min(nearest(w,u,1),nearest(minus(a,d),u,1),
               nearest(minus(c,a),v,1),nearest(minus(c,b),v,1))


def segments(legs,air,launch=True):
    pts=[tuple(p) for leg in legs for p in leg['points_m']]
    require(pts and all(len(p)==3 and all(map(isfinite,p)) for p in pts),'路线缺少三维坐标')
    require(all(leg['points_m'] for leg in legs),'空路线段')
    require(all(LOW<=p[2]<=HIGH if air else p[2]==0 for p in pts),'路线高度与设备不符')
    if air:
        if launch:
            pts.insert(0,(*pts[0][:2],0.))
        pts.append((*pts[-1][:2],0.))
    return list(pairwise(pts)) or [(pts[0],pts[0])]


def positions(hub,mode,*,fresh=False):
    result={}
    for uid in set(hub.devices(mode)) | set(hub.links[mode]):
        link=hub.links[mode].get(uid)
        air=link[2]['can_fly'] if link else hub.roster[uid].server=='drone-mcp'
        raw=hub.idle[mode].get(uid,{})
        if mode=='sitl':
            # An old pose can reserve a parked footprint, never certify a moving device.
            try:
                live=hub.monitor.sample(uid) if hub.monitor else None
            except Exception:
                live=None
            pos=live['position'] if live else None
            if pos is None and not fresh:
                pos=raw.get('position_m')
        else:
            owner=hub.owner(mode,uid) or {}
            pos=owner.get('states',{}).get(uid,{}).get('position_m')
            pos=pos or hub.parked.get(uid)
            if not pos and link:
                pos=link[2].get('home_m',[0,0,0])
            if not pos:
                entry=hub.roster[uid]
                if entry.server not in ('drone-mcp','rover-mcp'):
                    continue
                pos=[*(entry.home_xy or ((0,0) if air else HOME)),0]
        if pos is not None and len(pos)==3 and all(map(isfinite,pos)):
            result[uid]=(air,tuple(pos))
    return result


def reserve_pad(hub,job):
    mode=job['mode']
    if any(air and pad_occupied(p) for air,p in positions(hub,mode).values()):
        return True
    for other in hub.active.values():
        if other['mode']!=mode or (other is not job and not other.get('assigned')):
            continue
        for call in other.get('calls',()):
            uid=call['agent_id']
            link=hub.links[mode].get(uid)
            if link and link[2]['can_fly'] and (other.get('recall')
                    or call['args'].get('sites',[])[-1:]==['BASE']
                    or other.get('plans',{}).get(uid,[{}])[-1].get('site')=='BASE'):
                return True
    return False


class Occupied(Rejected):
    """A different job holds this corridor. Recheck the actual endpoint on release."""
    def __init__(self,uid,runner):
        super().__init__(f'等待 {uid} 释放路线')
        self.uid=uid
        self.runner=runner


def check(hub,job,*,handoff=False):
    """Hold the swept corridor while a job is active, then only its parked position."""
    mode=job['mode']
    poses=positions(hub,mode)
    paths={k:(air,[(p,p)]) for k,(air,p) in poses.items()}
    moving=set()
    holders={}
    for other in [j for j in hub.active.values() if j is not job]+[job]:
        if other['mode']!=mode or (other is not job and not other.get('assigned') and not other.get('adopt')):
            continue
        for uid,legs in other.get('plans',{}).items():
            if other is not job and other.get('states',{}).get(uid,{}).get('done'):
                continue
            link=hub.links[mode].get(uid)
            if not link and uid not in poses:
                continue
            air=link[2]['can_fly'] if link else poses[uid][0]
            launch=not (handoff if other is job else other.get('adopt') or
                       (uid in poses and poses[uid][1][2]>1.2))
            paths[uid]=(air,segments(legs,air,launch))
            moving.add(uid)
            if other is not job and other.get('id') in hub.runners:
                holders[uid]=hub.runners[other['id']]
    for a,b in combinations(paths,2):
        if a not in job['plans'] and b not in job['plans']:
            continue
        air,u=paths[a]
        flying,v=paths[b]
        gap=min(gap3(*x,*y) for x in u for y in v)
        job['clearance_m']=round(min(job.get('clearance_m',gap),gap),4)
        if gap<clearance(air,flying):
            for uid in (a,b):
                if uid in holders and uid not in job['plans'] and not holders[uid].done():
                    raise Occupied(uid,holders[uid])
            raise Rejected(f'{a} 与 {b} 路线间距不足 ({gap:.2f} m)')
        if {a,b}<=moving:
            xy=min(segment_gap(p[:2],q[:2],r[:2],s[:2]) for p,q in u for r,s in v)
            job['planned_gap_m']=min(job.get('planned_gap_m',xy),xy)


class Watch:
    """Project simultaneous relative motion from consecutive Gazebo observations."""
    def __init__(self):
        self.previous={}

    def risks(self,poses,now,predict=True):
        current={}
        for a,b in combinations(sorted(poses),2):
            air,p=poses[a]
            flying,q=poses[b]
            offset=minus(p,q)
            gap=dist(p,q)
            if (a,b) in self.previous:
                then,old=self.previous[a,b]
                dt=now-then
                if .04<=dt<=.4:
                    # Both positions must be compared at the same fraction of the interval.
                    delta=minus(offset,old)
                    gap=min(gap,nearest(old,delta,1.))
                    if predict:
                        vel=tuple(v/dt for v in delta)
                        gap=min(gap,nearest(offset,vel,LOOKAHEAD))
            current[a,b]=now,offset
            if gap<clearance(air,flying):
                yield a,b,gap
        self.previous=current
