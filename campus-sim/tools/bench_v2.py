"""Synthetic TB-240 observations. No device I/O, model client or reference labels."""
import time
from types import SimpleNamespace

import mcp_contract
import rover_contract
from harness_v2 import world
from operations import initial


def synthetic_devices(case):
    # No connection handles, live inventory, previous decisions, or labels.
    cargo = initial()['cargo']
    if 'med8' in case:
        next(c for c in cargo if c['id']=='MED8')['site'] = case['med8']
    devices = []
    links = {}
    for spec,battery in zip((mcp_contract,rover_contract),case['battery'],strict=True):
        tools = {n:SimpleNamespace(description=d,inputSchema=s) for n,(d,s) in spec.TOOLS.items()}
        p = spec.PROFILE
        device = dict(live=False,state='idle',done=True,sim_battery_pct=battery,
                      position_m=p.get('home_m',[0.,0.,0.]),payload_kg=0,cargo=cargo)
        devices.append((tools,p,device))
        links[p['agent_id']] = (None,tools,p)
    return devices,links


def snapshot(case):
    devices,links=synthetic_devices(case)
    states={p['agent_id']:state for _,p,state in devices}
    return world.Snapshot(links,states,next(iter(states.values()))['cargo'],set(),
                          {k:time.monotonic() for k in links})
