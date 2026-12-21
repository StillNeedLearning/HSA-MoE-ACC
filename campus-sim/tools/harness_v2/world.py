"""One authoritative inventory read per planning snapshot. No second heartbeat for busy jobs."""
import asyncio
from dataclasses import dataclass
import hashlib
import time

import device_io as agent
from layout import MAP, SITES, NAMES
from operations import World, task_energy_available
from parallel import require
from .devices import capabilities, SKILLS

FRESH_S = 3.0


@dataclass
class Snapshot:
    links: dict
    states: dict
    cargo: list
    busy: set
    observed: dict
    mode: str='synthetic'
    inventory_at: float | None=None

    def available(self, uid):
        d = self.states[uid]
        if (time.monotonic()-self.observed[uid] > FRESH_S or d.get('requires_intervention')
                or d.get('quarantined') or d['state']=='error'):
            return '不可用'
        # The first accepted status may have no pose yet. Allow waiting only.
        # The scheduler must sample again before planning a departure.
        if uid in self.busy:
            return '排队'
        if d.get('position_m') is None or not d['done'] or d['state']!='idle':
            return '不可用'
        return '空闲' if task_energy_available(self.links[uid][2],d) else '低电量'

    def context(self):
        choices = set()
        static, dynamic = [], []
        for uid in sorted(self.links):
            link = self.links[uid]
            p = link[2]
            choices.update(capabilities(link))
            d = self.states[uid]
            limit = '<' if p['payload_limit_exclusive'] else '≤'
            kind = '无人机' if p['can_fly'] else '地面小车' if p.get('roads_only') else p['kind']
            static.append(f"{uid} {kind} 自己的基地BASE={p.get('home_m',[0,0])[:2]} 载重{limit}{p['max_payload_kg']}kg " +
                          ','.join(capabilities(link)))
            pos = d['position_m']
            xy = [round(x,1) for x in pos[:2]] if pos else '?'
            dynamic.append(f"{uid} {self.available(uid)} 电量{d['sim_battery_pct']:.1f}% 位置{xy} 载重{d['payload_kg']}kg")
        skills = [f"{k} {' '.join(s.fields)} {s.description}" for k,s in SKILLS.items() if k in choices]
        sites = ' '.join(f"{NAMES[k].replace(' ','')}={k}{v}" for k,v in SITES.items() if k!='BASE')
        inventory = ' '.join(f"{i['id']} {i['label']} {i['kg']}kg@{i['site'] or i['carrier']}" for i in self.cargo)
        return ('地标(东,北)：'+sites+'\n'+'\n'.join(static+skills),
                '库存：'+inventory+'\n'+'\n'.join(dynamic))

    def revision(self):
        stable, current = self.context()
        now=time.monotonic()
        devices={uid:dict(age_ms=round(1000*(now-self.observed[uid])),
                          status=self.available(uid),pose_known=self.states[uid]['position_m'] is not None,
                          source='monitor' if uid in self.busy else 'MCP')
                 for uid in self.links}
        return dict(catalog=hashlib.sha256(stable.encode()).hexdigest()[:16],
                    state=hashlib.sha256(current.encode()).hexdigest()[:16],
                    map_version=MAP['version'],mode=self.mode,devices=devices,
                    inventory_at=self.inventory_at, at=time.time(),
                    sources=['map.json','world.json','MCP']+(['Gazebo'] if self.mode=='sitl' else []))


async def capture(hub, mode, links):
    links = dict(links)
    busy = {uid for uid in links if hub.owner(mode,uid)}
    observed = {}

    async def read(uid,link):
        if uid in busy:
            # Only the task owner polls state while running. Do not renew its watchdog here.
            raw = hub.idle[mode].get(uid)
            require(raw is not None, '等待设备首次观测')
            observed[uid] = hub.samples.get((mode,uid),0)
        else:
            async with asyncio.timeout(1.5):
                raw = await agent.state_of(link[0],link[2])
            observed[uid] = time.monotonic()
        d = dict(raw)
        d['quarantined'] = (mode,uid) in hub.quarantine
        if mode=='sitl':
            live = hub.monitor.sample(uid) if hub.monitor else None
            d['position_m'] = live['position'] if live else None
        elif uid not in busy:
            d['position_m'] = hub.parked.get(uid,link[2].get('home_m',[0,0,0]))
        return d

    readings = await asyncio.gather(*(read(k,l) for k,l in links.items()),return_exceptions=True)
    states={}
    for uid,d in zip(links,readings):
        if isinstance(d,BaseException) or hub.links[mode].get(uid) is not links[uid]:
            continue
        if (d['quarantined'] or d.get('requires_intervention') or d['state']=='error'
                or time.monotonic()-observed[uid]>FRESH_S or (mode=='sitl' and not d['position_m'])
                or (uid not in busy and (not d['done'] or d['state']!='idle'))):
            continue
        states[uid]=d
    require(states,'当前没有状态可用的设备')
    links={uid:links[uid] for uid in states}
    observed={uid:observed[uid] for uid in states}
    busy.intersection_update(states)
    ledger = World(mode).read()
    for uid,d in states.items():
        d['cargo'] = ledger['cargo']
        d['payload_kg'] = sum(i['kg'] for i in d['cargo'] if i['carrier']==uid)
        d['sim_battery_pct'] = ledger['batteries'].get(uid,100)
    return Snapshot(links,states,ledger['cargo'],busy,observed,mode,time.time())
