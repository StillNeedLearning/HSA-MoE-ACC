"""IF-MCP ground vehicle schema. Reuse common request, route and acknowledgement shapes."""
from copy import deepcopy
import json
from pathlib import Path
import time

import mcp_contract as common
from rover import HOME, MAX_V, MAX_W, STOPS, plan
from rover_drive import parking, status_path
from device_id import ROVER as AGENT

URI = f'agent://{AGENT}/state'
PROFILE = dict(version='1.0', agent_id=AGENT, kind='skid_steer', state_uri=URI, frame='ENU',
               position_unit='m', home='BASE', home_m=[*HOME,0.], sites=list(STOPS),
               can_fly=False,can_grasp=False,**common.capabilities(False),
               max_setpoint_speed_m_s=MAX_V, max_angular_speed_rad_s=MAX_W,
               roads_only=True,watchdog_s=common.WATCHDOG_S)
TOOLS = {
    'plan_route': ('Preview the road route. No motion.',common.TOOLS['plan_route'][1]),
    'drive': ('Drive on roads to listed sites and park. Poll every 250 ms. No cargo.',
              common.TOOLS['fly'][1]),
    'task_status': common.TOOLS['task_status'],
    **{k:common.TOOLS[k] for k in common.SKILLS},
    'return_home':common.TOOLS['return_home'],
    'abort': ('Cancel this task and brake in place.',common.TASK),
    'emergency_stop': ('Brake immediately without returning to parking.',common.obj({})),
}
TOOLS.update(common.trip_tools('drive'))
STATE, ACK, ROUTE = deepcopy((common.STATE,common.ACK,common.ROUTE))
for schema in (STATE,ACK,ROUTE):
    schema['properties']['agent_id'] = {'const':AGENT}
ACK['properties']['action']['enum'] = ['drive','abort','emergency_stop','return_home',*common.SKILLS]
props = STATE['properties']
props['payload_kg'] = {'type':'number','minimum':0,'maximum':10}
for key in ('armed','in_air','landing_error_m'):
    del props[key]
number = {'type':['number','null']}
props.update(stopped={'type':['boolean','null']},parking_error_m=number,yaw_rad=number,
             sensors=common.obj({'speed_m_s':number,'angular_rad_s':number,
                                 'wheel_rad_s':{'type':['array','null'],'items':{'type':'number'},
                                                'minItems':4,'maxItems':4}},
                                ['speed_m_s','angular_rad_s','wheel_rad_s']))
STATE['required'] = list(props)


def output_schema(name):
    return {'task_status':STATE,'plan_route':ROUTE,'plan_trip':ROUTE}.get(name,ACK)


def state_payload(raw, backend, task_id, active):
    data = common.state_payload(raw,backend,task_id,active)
    for key in ('armed','in_air','landing_error_m'):
        del data[key]
    data.update(agent_id=AGENT,stopped=raw.get('stopped'),parking_error_m=raw.get('parking_error_m'),
                yaw_rad=raw.get('yaw_rad'), sensors={k:raw.get(k) for k in
                                                  ('speed_m_s','angular_rad_s','wheel_rad_s')})
    return data


class Rover:
    def __init__(self,backend,agent_id=AGENT,home_xy=None):
        self.agent_id = agent_id
        self.home = parking(backend,agent_id,home_xy)
        self.path = status_path(backend,agent_id)

    def get_state(self):
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text())
        data['live'] = data['state'] not in common.TERMINAL and time.time()-data['updated']<.75
        return data

    def plan(self,*sites):
        return [(name,[(*p,0.) for p in path]) for name,path in plan(sites,self.home,home=self.home)]

    def worker(self,backend,task_id,timeout,sites):
        extra = [] if self.agent_id == AGENT else ['--home-xy',*map(str,self.home)]
        return ['/usr/bin/python3','-B',Path(__file__).with_name('rover_drive.py'),
                '--backend',backend,'--agent-id',self.agent_id,*extra,'--task',task_id,'--timeout',str(timeout),*sites]
