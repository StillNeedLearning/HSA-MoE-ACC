"""IF-MCP v1 draft. The only map-specific part of the wire contract is the site enum."""
from layout import SITES, NO_FLY
from operations import capabilities, INVENTORY, POINTS, SKILLS
from campus_map import LOW, HIGH
from mcp_flight import WATCHDOG_S

from device_id import DRONE as AGENT
URI = f'agent://{AGENT}/state'
DESTINATIONS = [s for s in SITES if s != 'BASE']
PROFILE = {
    'version': '1.0', 'agent_id': AGENT, 'kind': 'quadcopter', 'state_uri': URI,
    'frame': 'ENU', 'position_unit': 'm', 'home': 'BASE', 'sites': list(SITES),
    'can_fly': True, 'can_grasp': False, **capabilities(True), 'no_fly': NO_FLY,
    'cruise_altitude_m': [LOW, HIGH], 'max_setpoint_speed_m_s': 1.2,
    'max_vertical_setpoint_speed_m_s': .65, 'min_launch_battery_pct': 25,
    'return_battery_pct': 20, 'watchdog_s': WATCHDOG_S,
}

def obj(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required),
            'additionalProperties': False}


SITES_FIELD = {'type': 'array', 'minItems': 1, 'maxItems': 16,
               'items': {'type': 'string', 'enum': DESTINATIONS},
               'description': 'Ordered campus visits. No adjacent repeats.'}
TASK_ID = {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}
TASK = obj({'task_id': TASK_ID}, ['task_id'])
TOOLS = {
    'plan_route': ('Preview an obstacle-checked route without starting a flight.',
                   obj({'sites': SITES_FIELD}, ['sites'])),
    'fly': ('Fly to the listed sites in order. Poll task_status or read state every 250 ms until done. '
            'No heartbeat for 1 s triggers a stop. No payload or arbitrary coordinates.',
            obj({'sites': SITES_FIELD, 'timeout_s': {'type': 'integer', 'minimum': 1, 'maximum': 1800,
                                                    'default': 180}}, ['sites'])),
    'task_status': ('Read task progress or final result and renew its heartbeat.', TASK),
    'pause': ('Pause the outbound mission at a position setpoint.', TASK),
    'resume': ('Continue a paused mission.', TASK),
    'return_home': ('End visits and use the checked route back to BASE.', TASK),
    'abort': ('Cancel visits and return to BASE. Poll until cancelled.', TASK),
    'emergency_stop': ('Stop the current simulated mission, including a return. Brake and land if '
                       'the column is clear, otherwise hold for intervention. No motor cut.', obj({})),
}

SITE = {'enum':DESTINATIONS}
CARGO_ID = {'enum':list(INVENTORY)}
VISITS = obj({'sites':SITES_FIELD},['sites'])
TOOLS.update({
    'navigate': ('Visit campus sites in order.',VISITS),
    'inspect': ('Visit inspection points and report simulated arrival coordinates.',
                obj({'sites':dict(SITES_FIELD,items={'enum':POINTS})},['sites'])),
    'pickup': ('Collect one simulated parcel at its current location.',
               obj({'cargo_id':CARGO_ID,'source':SITE},['cargo_id','source'])),
    'deliver': ('Collect cargo at source and unload at destination.',
                obj({'cargo_id':CARGO_ID,'source':SITE,'destination':SITE},['cargo_id','source','destination'])),
    'unload': ('Unload a parcel already onboard at destination.',
               obj({'cargo_id':CARGO_ID,'destination':SITE},['cargo_id','destination'])),
    'recharge': ('Visit CHARGER and refill the simulated energy budget.',obj({})),
})
XYZ = {'type':'array','minItems':3,'maxItems':3,'items':{'type':'number'}}
CARGO = obj({'id':CARGO_ID,'label':{'type':'string'},'kg':{'type':'number','exclusiveMinimum':0},
             'site':{'enum':[*DESTINATIONS,None]},'carrier':{'type':['string','null']}},
             ['id','label','kg','site','carrier'])
EVENT = obj({'event':{'enum':['pickup','unload','inspect','recharge']},'site':SITE,
             'position_m':XYZ,'cargo_id':{'enum':[*INVENTORY,None]},'result':{'type':'string'}},
            ['event','site','position_m','cargo_id','result'])

# Application data carried in the MCP JSON resource and task_status structuredContent.
STATE = obj({
    'agent_id': {'const': AGENT}, 'backend': {'enum': ['sitl','dry-run']},
    'state': {'enum': ['idle','busy','charging','error']}, 'phase': {'type': 'string'},
    'task_id': {'anyOf': [TASK_ID, {'type':'null'}]}, 'live': {'type':'boolean'},
    'done': {'type':'boolean'}, 'target': {'enum': [*SITES, None]},
    'visited': {'type':'array', 'items':{'enum':list(SITES)}},
    'waypoint': {'type':['array','null'], 'items':{'type':'integer'}, 'minItems':2, 'maxItems':2},
    'position_m': {'type':['array','null'], 'items':{'type':'number'}, 'minItems':3, 'maxItems':3},
    'battery_pct': {'type':['number','null'], 'minimum':0, 'maximum':100},
    'sim_battery_pct':{'type':'number','minimum':0,'maximum':100},
    'cargo':{'type':'array','items':CARGO,'minItems':len(INVENTORY),'maxItems':len(INVENTORY)},
    'events':{'type':'array','items':EVENT},
    'skill':{'enum':[None,'fly','drive',*SKILLS]},
    'payload_kg': {'type':'number','minimum':0,'exclusiveMaximum':1}, 'armed': {'type':['boolean','null']}, 'in_air': {'type':['boolean','null']},
    'sensors': obj({'speed_m_s':{'type':['number','null'], 'minimum':0},
                    'motor_commands':{'type':['array','null'],'items':{'type':'number'},
                                      'minItems':4,'maxItems':4}}, ['speed_m_s','motor_commands']),
    'updated': {'type':['number','null']}, 'reason': {'type':['string','null']},
    'requires_intervention': {'type':'boolean'}, 'landing_error_m':{'type':['number','null']},
})
STATE['required'] = list(STATE['properties'])

TERMINAL = {'completed','returned','cancelled','timed_out','low_battery','failed','holding','stopped'}


def state_payload(raw, backend, task_id, active):
    phase = raw.get('state', 'idle')
    failed = phase in {'failed','holding'}
    return dict(agent_id=AGENT, backend=backend, task_id=task_id,
                state='error' if failed else ('charging' if active and phase=='charging' else 'busy' if active else 'idle'),
                skill=raw.get('skill'),events=raw.get('events',[]),phase=phase,
                live=bool(active and raw.get('updated') and raw.get('xyz') is not None
                          and raw.get('live')), done=not active, target=raw.get('target'),
                visited=raw.get('visited', []), waypoint=raw.get('waypoint'), position_m=raw.get('xyz'),
                battery_pct=raw.get('battery_pct'), payload_kg=0,
                armed=raw.get('armed'), in_air=raw.get('in_air'), updated=raw.get('updated'),
                sensors=dict(speed_m_s=raw.get('speed_m_s'), motor_commands=raw.get('motor_commands')),
                landing_error_m=raw.get('landing_error_m'), reason=raw.get('reason') or raw.get('error'),
                requires_intervention=bool(raw.get('requires_intervention') or (failed and raw.get('armed'))))


ACK = obj({
    'agent_id': {'const': AGENT}, 'backend': {'enum': ['sitl','dry-run']},
    'task_id': TASK_ID, 'accepted': {'const': True},
    'action': {'enum': [key for key in TOOLS if key not in ('plan_route', 'task_status')]},
}, ['agent_id','backend','task_id','accepted','action'])
ROUTE = obj({
    'agent_id': {'const': AGENT}, 'backend': {'enum': ['sitl','dry-run']},
    'legs': {'type':'array', 'items':obj({
        'site':{'enum':list(SITES)},
        'points_m':{'type':'array', 'items':{'type':'array', 'minItems':3,
                     'maxItems':3, 'items':{'type':'number'}}},
        'length_m':{'type':'number','minimum':0},
    }, ['site','points_m','length_m'])}
}, ['agent_id','backend','legs'])


def bind_schema(schema, agent_id):
    """Keep the shared schema immutable across concurrent sessions."""
    return dict(schema, properties=dict(schema['properties'], agent_id={'const':agent_id}))


def trip_tools(move):
    # Internal dispatch tools. Never let the model set its own departure pose.
    opts = obj({'origin':{'type':'array','items':{'type':'number'},'minItems':2,'maxItems':2},
                'home':{'type':'boolean'},'via':SITE,'previous':TASK_ID},['origin','home'])
    if move=='drive':
        opts['properties']['avoid_pad']={'type':'boolean'}
    targets = {'anyOf':[SITES_FIELD,{'const':['BASE']}]}
    choices = [obj({'action':{'const':k},'args':TOOLS[k][1]},['action','args']) for k in SKILLS]
    choices.append(obj({'action':{'const':move},'args':obj({'sites':targets},['sites'])},['action','args']))
    return {
        'plan_trip':('Preview travel from the current station.',obj({'sites':targets,'trip':opts},['sites','trip'])),
        'start_trip':('Start a checked station visit. Return only when requested.',
                      obj({'command':{'oneOf':choices},'trip':opts},['command','trip']))}


TOOLS.update(trip_tools('fly'))


def output_schema(name):
    return {'task_status': STATE, 'plan_route': ROUTE, 'plan_trip':ROUTE}.get(name, ACK)


def contract():
    return dict(profile=PROFILE, resource={'uri':URI, 'schema':STATE},
                tools={name:{'description':desc, 'inputSchema':schema,
                             'outputSchema':output_schema(name)}
                       for name,(desc,schema) in TOOLS.items()})


if __name__ == '__main__':
    import json
    print(json.dumps(contract(), indent=2))
