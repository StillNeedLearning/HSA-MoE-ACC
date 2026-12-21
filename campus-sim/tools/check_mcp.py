"""MCP client integration tests over real stdio, without a model or API key."""
import argparse
import asyncio
import os
from scenario_test import isolated
from drone_api import status_path
from datetime import timedelta
import json
from pathlib import Path
import time

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp_contract import PROFILE, STATE, TOOLS, URI, output_schema

ROOT = Path(__file__).resolve().parents[1]
STATE_CHECK = Draft202012Validator(STATE)


async def check(session, backend, case):
    init = await session.initialize()
    tools = {t.name:t for t in (await session.list_tools()).tools}
    assert set(tools) == set(TOOLS)
    for name, t in tools.items():
        assert t.meta['hsa/device'] == dict(PROFILE, backend=backend)
        assert t.inputSchema == TOOLS[name][1] and t.outputSchema == output_schema(name)
        Draft202012Validator.check_schema(t.inputSchema)
        Draft202012Validator.check_schema(t.outputSchema)
    resources = (await session.list_resources()).resources
    assert [str(r.uri) for r in resources] == [URI]
    print(f'{init.serverInfo.name} {init.protocolVersion} • {backend} • {len(tools)} tools • {URI}', flush=True)

    async def resource():
        response = await session.read_resource(URI)
        value = json.loads(response.contents[0].text)
        STATE_CHECK.validate(value)
        assert value['backend'] == backend
        return value

    async def call(name, **args):
        result = await session.call_tool(name, args)
        assert not result.isError, result.content
        value = result.structuredContent
        Draft202012Validator(output_schema(name)).validate(value)
        assert value['backend'] == backend
        return value

    async def reject(name, **args):
        result = await session.call_tool(name, args)
        assert result.isError, f'Expected rejection of {name} {args}'

    async def wait(job, phase=None, *, limit=95):
        deadline = time.monotonic()+limit
        last = None
        while time.monotonic() < deadline:
            s = await resource()
            assert s['task_id'] == job
            if s['phase'] != last:
                print(f"{s['phase']}   {s['target']}   {s['position_m']}", flush=True)
                last = s['phase']
            if phase and s['phase'] == phase and not s['done']:
                return s
            if s['done']:
                assert phase is None, s
                return await call('task_status', task_id=job)
            await asyncio.sleep(.12)
        raise TimeoutError('No matching progress or terminal state')

    initial = await resource()
    assert not initial['live'], 'Vehicle is busy'
    route = await call('plan_route', sites=['ZONE_A','TOWER'])
    assert len(route['legs'][0]['points_m']) > 2 and route['legs'][-1]['site'] == 'BASE'
    for args in ({}, {'sites':[]}, {'sites':['BASE']}, {'sites':['MARS']}, {'sites':['ZONE_A']*17},
                 {'sites':['TOWER','TOWER']}, {'sites':['TOWER'],'payload_kg':8},
                 {'sites':['TOWER'],'backend':'serial'}, {'sites':['TOWER'],'timeout_s':True},
                 {'sites':['TOWER'],'timeout_s':0}, {'sites':['TOWER'],'timeout_s':1801}):
        await reject('fly', **args)
    await reject('abort', task_id='0'*32)
    await reject('emergency_stop', arbitrary=True)
    assert (await resource())['task_id'] == initial['task_id']
    print('PASS discovery, schemas, route, invalid arguments', flush=True)

    if case in ('all','flight'):
        job = (await call('fly', sites=['ZONE_A','TOWER']))['task_id']
        await reject('fly', sites=['MEDBAY'])
        await reject('abort', task_id='f'*32)
        result = await wait(job)
        assert result['phase'] == 'completed' and result['visited'] == ['ZONE_A','TOWER','BASE'], result
        assert result['armed'] is False and result['in_air'] is False and result['landing_error_m'] < .3
        print('PASS complete, disarmed, error_m', result['landing_error_m'], flush=True)
    if case in ('all','abort'):
        job = (await call('fly', sites=['ZONE_A']))['task_id']
        await wait(job, 'flying')
        await call('pause', task_id=job)
        await wait(job, 'paused')
        await call('resume', task_id=job)
        await wait(job, 'flying')
        await call('abort', task_id=job)
        result = await wait(job)
        assert result['phase'] == 'cancelled' and not result['armed'], result
        print('PASS pause, resume, abort', flush=True)
    if case in ('all','stop'):
        job = (await call('fly', sites=['TOWER']))['task_id']
        await wait(job, 'takeoff')
        if backend == 'sitl':
            while True:
                s = await resource()
                if s['phase'] != 'takeoff' or s['position_m'][2] > 1.1:
                    break
                await asyncio.sleep(.1)
        await call('emergency_stop')
        result = await wait(job)
        assert result['phase'] == 'stopped' and result['reason'] == 'emergency_stop', result
        assert not result['armed'] and not result['in_air'] and not result['visited']
        print('PASS immediate stop request and controlled landing', flush=True)
    if case == 'all':
        job = (await call('fly', sites=['TOWER']))['task_id']
        await wait(job, 'flying')
        await call('return_home', task_id=job)
        result = await wait(job)
        assert result['phase'] == 'returned' and result['visited'] == ['BASE'], result
        print('PASS early return', flush=True)
        job = (await call('fly', sites=['TOWER'], timeout_s=2))['task_id']
        assert (await wait(job))['phase'] == 'timed_out'
        new_id = (await call('fly', sites=['TOWER']))['task_id']
        await wait(new_id, 'flying')
        await reject('pause', task_id=job)
        await asyncio.sleep(1.3)
        result = await wait(new_id)
        assert result['reason'] == 'heartbeat_lost' and result['phase'] == 'stopped', result
        assert (await call('task_status', task_id=job))['phase'] == 'timed_out'
        print('PASS timeout, stale command, missed heartbeat, task history')
        active = (await call('fly', sites=['ZONE_A']))['task_id']
        await wait(active, 'flying')
        return active


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', choices=('sitl','dry-run'), default='dry-run')
    parser.add_argument('--case', choices=('all','flight','abort','stop','discovery'))
    args = parser.parse_args()
    if args.backend == 'sitl' and args.case == 'all':
        parser.error('Run one SITL flight per invocation')
    params = StdioServerParameters(command=str(ROOT / 'drone-mcp'), args=['--backend',args.backend],env={'HSA_SCENARIO':os.environ['HSA_SCENARIO']})
    async with stdio_client(params) as (r,w):
        async with ClientSession(r,w,read_timeout_seconds=timedelta(seconds=15)) as session:
            active = await check(session, args.backend, args.case or ('all' if args.backend == 'dry-run' else 'flight'))
    if active:
        # The last dry-run intentionally loses the entire client, not just polling.
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            data = json.loads(status_path('dry-run').read_text())
            if data.get('task_id') == active and data.get('state') == 'stopped':
                assert data['reason'] == 'disconnected' and not data['armed'], data
                print('PASS client disconnect')
                return
            await asyncio.sleep(.1)
        raise TimeoutError('Flight worker did not stop after client disconnect')


if __name__ == '__main__':
    with isolated():
        asyncio.run(main())
