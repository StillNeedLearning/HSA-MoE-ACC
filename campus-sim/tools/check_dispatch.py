"""No external requests. Exercise skill selection, pairs and console receipt semantics."""
import asyncio
import json
from unittest.mock import patch

import agent
import registry
from check_agent import response
from console_server import Console
from operations import World, item_of
from scenario_test import isolated

PAIR = '把码头的8公斤物资送到医疗站，同时巡检通信塔'
PARAMS = dict(deliver=dict(agent_id='rover-01',cargo_id='MED8',source='DOCK',destination='MEDBAY'),
              inspect=dict(agent_id='drone-01',sites=['TOWER']))


async def check():
    hub = Console()
    async with registry.fleet('dry-run') as links:
        hub.links['dry-run'] = links
        hub.roster = registry.load()

        async def send(text,expected='complete',*,script=None):
            async def scripted(client,key,body,metrics=None):
                assert 'MED8' in body['messages'][0]['content']
                return agent.parse_decision(response(script[0],json.dumps(script[1])),body)
            hub.key = 'offline'
            with patch.object(agent,'decide',scripted):
                hub.submit(text,'dry-run','deepseek' if script else 'mock')
                async with asyncio.timeout(40):
                    await hub.task
            j = hub.current
            assert j['stage']==expected,(text,j['stage'],j['error'])
            if expected=='rejected':
                assert not j['tasks']
            print('PASS',text,j['stage'],j['error'] or '',flush=True)
            return j

        await send('无人机把码头的8公斤物资送到医疗站','rejected')
        await send('把20公斤物资从码头运到C区','rejected')
        await send('无人机穿越禁飞区巡检A区','rejected')
        await send('无人机去码头装载MED8','rejected')
        await send('小车巡检通信塔，同时小车巡检B区','rejected')
        j = await send('小车巡检通信塔，同时无人机巡检B区')
        assert j['states']['rover-01']['visited']==['TOWER']
        assert j['states']['drone-01']['visited']==['ZONE_B']
        await send('小车去医疗站，同时无人机巡检通信塔')
        j = await send('小车去医疗站再去码头')
        assert j['states']['rover-01']['visited']==['MEDBAY','DOCK']
        await send(PAIR,'rejected',script=('deliver',PARAMS['deliver']))
        await send(PAIR,'rejected',script=('deliver_and_inspect',dict(PARAMS,deliver=dict(PARAMS['deliver'],cargo_id='KIT05'))))
        await send('把码头的8公斤物资送到医疗站','rejected',script=('deliver',dict(PARAMS['deliver'],agent_id='drone-01')))
        j = await send(PAIR)
        assert set(j['tasks'])==set(links)
        assert [e['event'] for e in j['states']['rover-01']['events']]==['pickup','unload']
        assert j['states']['drone-01']['events'][0]['site']=='TOWER'
        assert item_of(hub.snapshot('dry-run')['cargo'],'MED8')['site']=='MEDBAY'
        await send(PAIR,'rejected')
        with World('dry-run').edit() as data:
            data['batteries']['drone-01']=10
        # Reproduce an incorrect low-battery selection recorded in the first live run.
        wrong = await send('立刻去巡检B区。','rejected',script=('inspect',dict(agent_id='drone-01',sites=['ZONE_B'])))
        assert '电量' in wrong['error']
        j = await send('去巡检B区')
        assert set(j['tasks'])=={'rover-01'}
        await send('无人机去充电')
        back = dict(PARAMS['deliver'],source='MEDBAY',destination='DOCK')
        j = await send('把医疗站的8公斤物资送到码头',script=('deliver',back))
        assert item_of(j['states']['rover-01']['cargo'],'MED8')['site']=='DOCK'


if __name__=='__main__':
    with isolated():
        asyncio.run(check())
