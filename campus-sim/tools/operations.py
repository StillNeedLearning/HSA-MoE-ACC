"""Shared simulation world. No writes to a vehicle or to PX4 telemetry."""
from contextlib import contextmanager, ExitStack
import fcntl
import json
import os
from pathlib import Path
import re

from layout import SITES, INVENTORY, POINTS
from device_id import validate_id

SKILLS = ('navigate','inspect','pickup','deliver','unload','recharge')
FREIGHT = ('pickup','deliver','unload')
ROOT = Path(__file__).resolve().parents[1]/'.runtime'


def capabilities(air):
    return dict(can_carry=True,max_payload_kg=1 if air else 10,payload_limit_exclusive=air,
                capacity_wh=60 if air else 180,wh_per_m=.21 if air else .18,
                reserve_pct=20 if air else 10,inspection_sites=POINTS,
                inspection_mode='air' if air else 'ground',charger='CHARGER',simulated_services=True)


def initial():
    return dict(batteries={},cargo=[dict(id=uid,label=label,kg=kg,site=site,carrier=None)
                                   for uid,(label,kg,site) in INVENTORY.items()])


def check(condition,message):
    if not condition:
        raise ValueError(message)


def item_of(cargo,uid):
    item = next((c for c in cargo if c['id']==uid),None)
    check(item is not None,'货物不存在')
    return item


def stops(action,args):
    if action=='recharge':
        return ['CHARGER']
    if action in FREIGHT:
        return [args[k] for k in ('source','destination') if k in args]
    return args['sites']


def fits_payload(profile,weight):
    limit = profile['max_payload_kg']
    return profile['can_carry'] and 0<weight and (
        weight<limit if profile['payload_limit_exclusive'] else weight<=limit)


def task_energy_available(profile,state):
    pct = state['sim_battery_pct']
    return pct>=profile.get('min_launch_battery_pct',0) and pct>profile['reserve_pct']


def validate(profile,state,action,args,lengths=None):
    """Run at both trust boundaries. Mass is resolved from inventory, never supplied by the model."""
    uid = profile['agent_id']
    cargo = state['cargo']
    held = next((c for c in cargo if c['carrier']==uid),None)
    sites = stops(action,args)
    check(sites and (all(s in SITES and s!='BASE' for s in sites) or
          (action in ('fly','drive') and sites==['BASE']))
          and all(a!=b for a,b in zip(sites,sites[1:])),'无效或连续重复的目的地')
    if action=='inspect':
        check(all(s in profile['inspection_sites'] for s in sites),'未配置该巡检点')
    weight = held['kg'] if held else 0
    if action in FREIGHT:
        item = item_of(cargo,args['cargo_id'])
        weight = item['kg']
        check(fits_payload(profile,weight),'货物超出设备载重限制')
        if action=='unload':
            check(held is item,'该设备未装载指定货物')
        else:
            check(not held,'设备已有货物，请先卸载')
            check(item['site']==args['source'] and not item['carrier'],'货物不在指定取货点')
    pct = state['sim_battery_pct']
    if action!='recharge' and sites!=['BASE']:
        check(task_energy_available(profile,state),'模拟电量不足，请先充电')
    if lengths is None:
        return
    # Debit one segment on departure. A cancelled segment still consumes its booked energy.
    costs = []
    for i,length in enumerate(lengths):
        loaded = bool(held)
        if action in ('pickup','deliver'):
            loaded = i>0 and (action=='pickup' or i==1)
        elif action=='unload':
            loaded = i==0
        factor = 1+.25*weight/profile['max_payload_kg'] if loaded else 1.
        wh = length*profile['wh_per_m']*factor
        costs.append(round(100*wh/profile['capacity_wh'],3))
    if action=='recharge':
        check(pct>=costs[0]+1 and 100-sum(costs[1:])>=profile['reserve_pct'],'电量不足以到达充电站')
    elif sites==['BASE']:
        check(pct>=costs[0]+1,'电量不足以返回基地')
    else:
        check(pct-sum(costs)>=profile['reserve_pct'],'预计剩余电量不足，请先充电')
    return costs


def runtime_dir(mode):
    """Keep shared Gazebo and default campus paths stable. Scope other dry runs."""
    if mode=='dry-run' and os.getenv('HSA_SCENARIO','campus')!='campus':
        return World(mode).root
    return ROOT


class World:
    def __init__(self,mode):
        name = os.environ.get('HSA_SCENARIO','campus')
        check(mode in ('dry-run','sitl') and re.fullmatch('[a-z0-9_-]{1,48}',name),'Invalid scenario')
        self.root = ROOT/'scenarios'/name/mode
        self.root.mkdir(parents=True,exist_ok=True)
        self.path = self.root/'world.json'

    def read(self):
        return json.loads(self.path.read_text()) if self.path.exists() else initial()

    @contextmanager
    def edit(self):
        with (self.root/'world.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            data = self.read()
            yield data
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+'\n')
            tmp.replace(self.path)

    def state(self,uid):
        data = self.read()
        cargo = data['cargo']
        held = next((c for c in cargo if c['carrier']==uid),None)
        return dict(sim_battery_pct=data['batteries'].get(uid,100),cargo=cargo,
                    payload_kg=held['kg'] if held else 0)

    @contextmanager
    def reserve(self,uid,args):
        # Worker inherits locks even if the MCP parent is killed. No stale reservation records.
        names = ['device-'+validate_id(uid)]
        if 'cargo_id' in args:
            check(args['cargo_id'] in INVENTORY,'未知货物')
            names.append('cargo-'+args['cargo_id'])
        with ExitStack() as stack:
            locks = [stack.enter_context((self.root/(n+'.lock')).open('a')) for n in names]
            for lock in locks:
                try:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError('设备或货物正在使用中') from None
            yield tuple(f.fileno() for f in locks)


class Worker:
    """Called only by the simulated motion process, at confirmed waypoints."""
    def __init__(self,mode,status,config=None):
        self.status = status
        self.config = config or json.loads(os.environ.pop('HSA_SIM_OPERATION','null'))
        if self.config:
            self.world = World(mode)
            self.uid,self.action,self.args,self.costs = self.config
            status.update(skill=self.action,events=[])

    def debit(self,index):
        if self.config:
            with self.world.edit() as data:
                cells = data['batteries']
                cells[self.uid] = max(0,round(cells.get(self.uid,100)-self.costs[index],3))

    def arrive(self,site,position):
        if not self.config or site=='BASE':
            return
        event = self.action
        if event in FREIGHT:
            event = 'pickup' if site==self.args.get('source') else 'unload'
            with self.world.edit() as data:
                item = item_of(data['cargo'],self.args['cargo_id'])
                if event=='pickup':
                    check(item['site']==site and not item['carrier'],'货物位置已变化')
                    item.update(site=None,carrier=self.uid)
                else:
                    check(item['carrier']==self.uid,'装载状态不匹配')
                    item.update(site=site,carrier=None)
        elif event=='recharge':
            check(site=='CHARGER','未到达充电站')
            with self.world.edit() as data:
                data['batteries'][self.uid] = 100
        elif event!='inspect':
            return
        self.status['events'].append(dict(event=event,site=site,cargo_id=self.args.get('cargo_id'),
            position_m=[round(x,3) for x in position],result='到点确认' if event=='inspect' else '完成'))

    @property
    def charging(self):
        return bool(self.config and self.action=='recharge')
