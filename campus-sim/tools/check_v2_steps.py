"""Exercise V2 read-only and sequential permissions with isolated stdio dry-run devices."""
import asyncio
from unittest.mock import patch
import httpx
import device_io
import registry
from harness_v2 import inference
from harness_v2.scheduler import Harness
from operations import World, item_of
from scenario_test import isolated
from web_api import make_app

MODE='dry-run'
D,R='drone-01','rover-01'


async def main():
    async with registry.fleet(MODE) as links:
        model_calls=[]
        async def fixed(job,view):
            model_calls.append(job['id'])
            return inference.parse(output,view.links)
        hub=Harness(backend=fixed)
        hub.links[MODE]=links
        hub.roster=registry.load()
        ledger=World(MODE)
        async def send(script):
            nonlocal output
            output=script
            uid=hub.submit('离线验收',MODE,'lfm3')
            await asyncio.wait_for(hub.task,45)
            await asyncio.sleep(0)
            assert model_calls.count(uid)==1
            return hub.current
        output=D+' navigate ZONE_A\n'+R+' navigate DOCK'
        url='http://127.0.0.1:8782'
        app=make_app(8782,hub)
        before=ledger.read()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url=url) as client:
            with patch.object(device_io,'start_task',side_effect=AssertionError) as start:
                for text,devices in [('只预览小车去码头的路线，不要执行。',{D,R}),('小车返航',{R})]:
                    res=await client.post('/api/preview',json=dict(text=text,engine='lfm3',mode=MODE),
                                          headers={'origin':url})
                    assert res.status_code==202,res.text
                    await hub.task
                    job=hub.current
                    assert job['stage']=='preview' and set(job['plans'])==devices and not job['tasks'],job
                start.assert_not_called()
        assert ledger.read()==before
        print('PASS preview cannot move devices including direct BASE')
        with patch.object(device_io,'start_task',side_effect=AssertionError) as start:
            job=await send(R+' navigate DOCK ; unload MED8 ZONE_A')
            assert job['stage']=='rejected',job
            start.assert_not_called()
        job=await send(R+' pickup MED8 DOCK ; unload MED8 ZONE_A ; navigate BASE')
        assert job['stage']=='complete' and len(job['steps'])==3,job.get('error')
        assert len({step['tasks'][R] for step in job['steps']})==3
        assert item_of(ledger.read()['cargo'],'MED8')['site']=='ZONE_A'
        assert job['states'][R]['visited']==['BASE']
        print('PASS sequential stock, receipts, single inference and BASE')
        job=await send(D+' inspect TOWER ; recharge\n'+R+' navigate ZONE_B')
        assert job['stage']=='complete' and len(job['steps'])==2,job.get('error')
        assert set(job['steps'][0]['tasks'])=={D,R} and set(job['steps'][1]['tasks'])=={D}
        assert ledger.read()['batteries'][D]==100
        print('PASS parallel first step, then drone recharge')
        execute=hub.execute
        async def drain(job,links,calls):
            await execute(job,links,calls)
            with ledger.edit() as data:
                data['batteries'][R]=6
        with patch.object(hub,'execute',drain):
            job=await send(R+' navigate ZONE_C ; inspect TOWER')
        assert job['stage']=='partial' and len(job['steps'])==1 and '电量' in job['error'],job
        print('PASS battery change stops remaining steps')


if __name__=='__main__':
    with isolated():
        asyncio.run(main())
