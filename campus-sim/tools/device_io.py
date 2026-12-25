"""Simulation MCP operations shared by legacy clients and the standalone harness."""
import asyncio
from contextvars import ContextVar
import json
from pathlib import Path
import sys
import time
from jsonschema import Draft202012Validator
from operations import SKILLS, stops, validate
from parallel import Rejected, require, measure
from registry import state_of

ROOT = Path(__file__).resolve().parents[1]

# Dispatch callbacks share the owner’s heartbeat.
observer = ContextVar('observer',default=None)
# The scheduler owns departure poses and in-flight transitions.
trips = ContextVar('trips',default={})
handoff = ContextVar('handoff',default=None)


def itinerary(profile,sites):
    options = trips.get().get(profile['agent_id'])
    return list(sites) if options and (not options['home'] or sites==['BASE']) else [*sites,'BASE']


def notify(event,profile,value):
    callback = observer.get()
    if callback:
        callback(event,profile['agent_id'],value)

def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)

def action_for(profile):
    return 'fly' if profile['can_fly'] else 'drive'

def no_duplicates(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), '模型参数含重复字段')
    return result

async def preview(link, name, sites):
    session, tools, profile = link
    if name == 'UNKNOWN':
        print('UNKNOWN • 不派单', flush=True)
        return
    action = action_for(profile)
    require(name in ('plan_route',action), '不允许的任务类型')
    args = {'sites':sites}
    options = trips.get().get(profile['agent_id'])
    wire = 'plan_trip' if options else 'plan_route'
    if options:
        args['trip'] = options
    require(Draft202012Validator(tools[wire].inputSchema).is_valid(args), 'MCP 参数无效')
    preview = await session.call_tool(wire,args)
    require(not preview.isError and preview.structuredContent['agent_id']==profile['agent_id']
            and preview.structuredContent['backend']==profile['backend'], 'MCP 路线校验拒绝任务')
    legs = preview.structuredContent['legs']
    require([leg['site'] for leg in legs] == itinerary(profile,sites), '路线与目标不一致')
    print(profile['agent_id'],profile['backend'], '→'.join(itinerary(profile,sites)), round(sum(l['length_m'] for l in legs),2),
          'm', flush=True)
    notify("plan",profile,legs)
    return legs


async def ready(link):
    session, _, profile = link
    rover = not profile['can_fly']
    state = await state_of(session, profile)
    require(state['state']=='idle' and state['done'] and not state['requires_intervention']
            and (rover or (not state['in_air'] and not state['armed'])), '设备未就绪')


async def start_task(link,action,sites,args=None):
    session, _, profile = link
    arguments = {'sites':sites} if args is None else args
    options = trips.get().get(profile['agent_id'])
    if options:
        ack = await session.call_tool('start_trip',dict(command=dict(action=action,args=arguments),trip=options))
    else:
        ack = await session.call_tool(action,arguments)
    require(not ack.isError and ack.structuredContent['accepted']
            and ack.structuredContent['agent_id']==profile['agent_id']
            and ack.structuredContent['backend']==profile['backend']
            and ack.structuredContent['action']==action, '任务未被接收')
    return ack.structuredContent['task_id']


async def start_and_monitor(link,action,sites,args=None,*,adopt=None):
    session, _, profile = link
    rover = not profile['can_fly']
    task = adopt or await start_task(link,action,sites,args)
    notify('accepted',profile,task)
    previous = None
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        state = await state_of(session, profile)
        require(state['task_id'] == task, '收到其他任务的状态')
        notify('state',profile,state)
        progress = state['phase'], state['target']
        if previous != progress:
            print(profile['agent_id'], *progress, state['position_m'], flush=True)
            previous = progress
        arrived = state['phase']=='handoff' and not rover and handoff.get()
        if state['done'] or arrived:
            require((state['phase']=='completed' or arrived) and state['visited']==itinerary(profile,sites)
                    and not state['requires_intervention'], '任务未完成，检查任务记录')
            if rover:
                require(state['stopped'] and state['parking_error_m'] is not None
                        and state['parking_error_m'] <= .11, '未确认停车')
                fields = ('parking_error_m','stopped')
            elif arrived:
                require(state['armed'] and state['in_air'],'空中交接状态异常')
                fields = ('armed','in_air')
            else:
                require(state['armed'] is False and state['in_air'] is False, '未确认完整着陆')
                fields = ('landing_error_m','armed')
            receipt = {k:state[k] for k in ('agent_id','task_id','visited',*fields)}
            if action in SKILLS:
                expected = {'deliver':['pickup','unload'],'navigate':[],'inspect':['inspect']*len(sites)}.get(action,[action])
                events = state['events']
                require(state['skill']==action and [e['event'] for e in events]==expected
                        and [e['site'] for e in events]==(sites if expected else [])
                        and all(e['cargo_id']==args.get('cargo_id') for e in events),'缺少业务回执')
                receipt.update(events=events,skill=action,payload_kg=state['payload_kg'],
                               sim_battery_pct=state['sim_battery_pct'])
            if arrived:
                if not await handoff.get()(link,state):
                    await asyncio.sleep(.12)
                    continue
                receipt['handoff'] = True
            print(compact(receipt), flush=True)
            return receipt
        # Accelerated rover simulation needs sub-turn telemetry at tight corners.
        await asyncio.sleep(.035 if rover and profile['backend']=='dry-run' else .18)
    raise Rejected('任务超时，关闭连接触发本地停止')

async def stop_session(link):
    # emergency_stop is scoped to this client's worker, even if its ACK was lost.
    session,_,profile = link
    try:
        async with asyncio.timeout(40):
            await session.call_tool('emergency_stop',{})
            while True:
                state = await state_of(session,profile)
                notify('state',profile,state)
                if state['done']:
                    stopped = (state['stopped'] if 'stopped' in state else
                               state['armed'] is False and state['in_air'] is False)
                    if state['task_id'] and (not stopped or state['requires_intervention']):
                        raise Rejected('未确认停止')
                    print(profile['agent_id'],'停止检查',state['phase'],flush=True)
                    return
                await asyncio.sleep(.15)
    except Exception:
        print(profile['agent_id'],'未确认停止，请检查仿真状态', file=sys.stderr,flush=True)


async def prepare(link,call):
    action,args = call['tool'],call['args']
    sites = stops(action,args)
    legs = await preview(link,'plan_route',sites)
    state = await state_of(link[0],link[2])
    preflight(link[2],state,action,args,[leg['length_m'] for leg in legs])
    return legs


def preflight(profile,state,action,args,lengths):
    try:
        validate(profile,state,action,args,lengths)
    except ValueError as exc:
        raise Rejected(str(exc)) from exc
