"""End-to-end simulation skill checks using isolated inventory and real MCP stdio."""
import asyncio

from scenario_test import isolated
from operations import World, item_of
import registry


async def check():
    async with registry.fleet('dry-run') as links:
        drone,car = links['drone-01'],links['rover-01']

        async def state(link):
            return await registry.state_of(link[0],link[2])

        async def start(link,action,**args):
            result = await link[0].call_tool(action,args)
            assert not result.isError,result.content
            return result.structuredContent['task_id']

        async def reject(link,action,**args):
            result = await link[0].call_tool(action,args)
            assert result.isError,(action,args)

        async def wait(link,task,phase='completed',interrupt=None):
            phases = set()
            async with asyncio.timeout(32):
                while True:
                    s = await state(link)
                    assert s['task_id']==task
                    phases.add(s['state'])
                    if s['done']:
                        assert s['phase']==phase,(s['phase'],s['reason'])
                        return s,phases
                    if interrupt:
                        interrupt = await interrupt(s)
                    await asyncio.sleep(.10)

        await reject(drone,'pickup',cargo_id='BOX1',source='ZONE_A')
        await reject(drone,'deliver',cargo_id='MED8',source='DOCK',destination='MEDBAY')
        await reject(car,'pickup',cargo_id='MED8',source='ZONE_C')
        await reject(car,'deliver',cargo_id='MED8',source='DOCK',destination='DOCK')
        await reject(car,'pickup',cargo_id='MED8',source='DOCK',kg=.01)
        await reject(car,'unload',cargo_id='MED8',destination='DOCK')
        await reject(car,'inspect',sites=['CHARGER'])
        print('PASS overload, bad source, empty vehicle, invalid targets and mass injection',flush=True)
        t = await start(drone,'pickup',cargo_id='KIT05',source='DOCK')
        await reject(car,'pickup',cargo_id='KIT05',source='DOCK')
        s,_ = await wait(drone,t)
        assert s['payload_kg']==.5 and item_of((await state(car))['cargo'],'KIT05')['carrier']=='drone-01'
        await reject(drone,'pickup',cargo_id='BOX1',source='ZONE_A')
        s,_ = await wait(drone,await start(drone,'unload',cargo_id='KIT05',destination='ZONE_A'))
        assert s['payload_kg']==0 and item_of(s['cargo'],'KIT05')['site']=='ZONE_A'
        print('PASS exclusive cargo reservation and independent pickup/unload',flush=True)
        for link in (car,drone):
            s,_ = await wait(link,await start(link,'inspect',sites=['ZONE_B']))
            assert s['events'][0]['event']=='inspect' and s['events'][0]['site']=='ZONE_B'
            with World('dry-run').edit() as data:
                data['batteries'][link[2]['agent_id']]=10
            await reject(link,'inspect',sites=['TOWER'])
            s,phases = await wait(link,await start(link,'recharge'))
            assert 'charging' in phases and 85<s['sim_battery_pct']<100 and s['events'][0]['event']=='recharge'
            print('PASS inspection, low battery, charging',s['agent_id'],s['sim_battery_pct'],flush=True)
        t = await start(car,'deliver',cargo_id='BOX10',source='ZONE_C',destination='DOCK')
        async def interrupt(s):
            if s['payload_kg']==10:
                await start(car,'emergency_stop')
                return None
            return interrupt
        s,_ = await wait(car,t,'stopped',interrupt)
        assert s['payload_kg']==10 and [e['event'] for e in s['events']]==['pickup']
        await wait(car,await start(car,'unload',cargo_id='BOX10',destination='ZONE_C'))
        t = await start(car,'navigate',sites=['DOCK'])
        async def home(s):
            if s['phase']=='driving':
                await start(car,'return_home',task_id=t)
                return None
            return home
        s,_ = await wait(car,t,'returned',home)
        assert s['stopped'] and s['visited']==['BASE']
        print('PASS 10 kg accepted, interrupted delivery retained cargo, rover return',flush=True)


if __name__=='__main__':
    with isolated():
        asyncio.run(check())
