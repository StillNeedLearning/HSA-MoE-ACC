"""Exercise rover-mcp over stdio. No API key. SITL mode drives the Gazebo model."""
import argparse
import asyncio
import os
from scenario_test import isolated
import json
from pathlib import Path
import time

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import rover_contract as spec

ROOT = Path(__file__).resolve().parents[1]


async def check(session, backend):
    await session.initialize()
    tools = {t.name:t for t in (await session.list_tools()).tools}
    assert tools.keys() == spec.TOOLS.keys()
    for name,t in tools.items():
        assert t.inputSchema == spec.TOOLS[name][1]
        assert t.outputSchema == spec.output_schema(name)
        assert t.meta['hsa/device'] == dict(spec.PROFILE,backend=backend)
        Draft202012Validator.check_schema(t.outputSchema)
    assert [str(r.uri) for r in (await session.list_resources()).resources] == [spec.URI]

    async def call(name, **args):
        result = await session.call_tool(name,args)
        assert not result.isError, result.content
        data = result.structuredContent
        Draft202012Validator(spec.output_schema(name)).validate(data)
        assert data['backend'] == backend
        return data

    async def reject(name, **args):
        assert (await session.call_tool(name,args)).isError

    async def wait(task, moving=False):
        end = time.monotonic()+95
        while time.monotonic() < end:
            s = json.loads((await session.read_resource(spec.URI)).contents[0].text)
            Draft202012Validator(spec.STATE).validate(s)
            assert s['task_id']==task
            if s['done']:
                assert not moving and s['stopped'] and not s['requires_intervention'], s
                if backend=='sitl':
                    assert max(map(abs,s['sensors']['wheel_rad_s'])) < .25
                return await call('task_status',task_id=task)
            if moving and (s['sensors']['speed_m_s'] or 0) > .25:
                return
            await asyncio.sleep(.1)
        raise TimeoutError('Rover did not reach expected state')

    route = await call('plan_route',sites=['MEDBAY'])
    assert [l['site'] for l in route['legs']]==['MEDBAY','BASE']
    assert route['legs'][-1]['points_m'][-1]==spec.PROFILE['home_m']
    for args in ({'sites':['BASE']},{'sites':['DOCK']*2},{'sites':['MARS']},
                 {'sites':['MEDBAY'],'payload_kg':8},{'sites':['DOCK'],'timeout_s':0}):
        await reject('drive',**args)
    print('PASS tools, state URI, route and invalid requests',flush=True)
    for action, expected, reason in [('emergency_stop','stopped','emergency_stop'),
                                     ('disconnect','stopped','heartbeat_lost'),
                                     ('abort','cancelled','cancel'),
                                     ('timeout','timed_out','timeout'),
                                     ('drive','completed',None)]:
        args = {'timeout_s':1} if action=='timeout' else {}
        task = (await call('drive',sites=['MEDBAY'],**args))['task_id']
        await reject('drive',sites=['ZONE_C'])
        await reject('abort',task_id='e'*32)
        if action not in ('drive','timeout'):
            await wait(task,moving=True)
            if action=='disconnect':
                await asyncio.sleep(1.35)
            elif action=='abort':
                await call(action,task_id=task)
            else:
                await call(action)
        s = await wait(task)
        assert s['phase']==expected and s['reason']==reason, s
        if action=='drive':
            assert s['visited']==['MEDBAY','BASE'] and s['parking_error_m']<=.11
        print('PASS',action,task,s['phase'],s['reason'],s['position_m'],s['parking_error_m'],flush=True)


async def main(backend):
    params = StdioServerParameters(command=str(ROOT/'rover-mcp'),args=['--backend',backend],env={'HSA_SCENARIO':os.environ['HSA_SCENARIO']})
    async with stdio_client(params) as (rx,tx):
        async with ClientSession(rx,tx) as session:
            await check(session,backend)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', choices=('dry-run','sitl'),default='dry-run')
    with isolated():
        asyncio.run(main(parser.parse_args().backend))
