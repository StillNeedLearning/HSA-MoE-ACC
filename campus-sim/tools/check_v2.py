"""IF-01 and IF-07 contract checks plus real stdio simulation. No external API."""
import asyncio
import json
import time
from unittest.mock import patch
import httpx

import device_io as agent
import registry
from scenario_test import isolated
from web_api import make_app
from harness_v2 import inference, validation, world as snapshots
from harness_v2.scheduler import Harness
from operations import World, item_of, initial
from parallel import Rejected

CASES=json.loads((agent.ROOT/'docs/contracts/v2/examples.json').read_text())['cases']
PAIR=CASES[1]['text']
GOOD=CASES[1]['output']
D='drone-01'
R='rover-01'
MODE='dry-run'


async def main():
    async with registry.fleet(MODE) as links:
        for c in CASES:
            try:
                actual=inference.parse(c['output'],links,c.get('finish','stop'))
            except Rejected:
                assert c.get('error')
            else:
                assert actual==c['expected']
        print('PASS IF-01')
        world=World(MODE)
        def reset():
            with world.edit() as data:
                data.clear()
                data.update(initial())
        async def fixed(job,view):
            job['modelOutput']={'raw':output}
            return inference.parse(output,links)
        def hub():
            h=Harness(backend=fixed)
            h.links[MODE]=links
            h.roster=registry.load()
            return h
        async def send(h,text,script,*,preview_only=False):
            nonlocal output
            output=script
            h.submit(text,MODE,'mock',preview_only=preview_only)
            await asyncio.wait_for(h.task,45)
            await asyncio.sleep(0)
            j=h.current
            print(j['text'],j['stage'],j['error'],flush=True)
            return j
        output=GOOD
        h=hub()
        result=await send(h,PAIR,GOOD)
        assert result['stage']=='complete',result
        assert set(result['tasks'])==set(links)
        assert item_of(world.read()['cargo'],'MED8')['site']=='MEDBAY'
        assert [e['event'] for e in result['states'][R]['events']]==['pickup','unload']
        assert result['states'][D]['visited']==['TOWER']
        assert len(set(result['subtasks'].values()))==2
        assert all(result['tasks'][k]==result['outcomes'][k]['receipt']['task_id'] for k in links)
        print('PASS 01')
        reset()
        for script in (GOOD.replace(R,D),GOOD.replace('MEDBAY',''), 'UNKNOWN', 'UNKNOWN\n'+GOOD.splitlines()[0],
                       D+' deliver MED8 DOCK MEDBAY', R+' navigate MARS', R+' deliver MED8 ZONE_C MEDBAY',
                       R+' navigate DOCK\n'+R+' navigate ZONE_A'):
            with patch.object(agent,'start_task') as start:
                j=await send(hub(),PAIR,script)
                assert j['stage']=='rejected' and not j['tasks']
                start.assert_not_called()
        print('PASS 02')
        # Simulators execute the actual model choice even when the benchmark would fail it.
        # Use both original console responses, without asking a model to reproduce them.
        for who,device,sites in [('小车',R,['ZONE_C','DOCK']),
                                 ('无人机',D,['DOCK','CHARGER','ZONE_C','DOCK'])]:
            reset()
            text=who+'从当前位置去码头，再去C区，最后去码头。'
            j=await send(hub(),text,device+' navigate '+' '.join(sites))
            assert j['stage']=='complete',j['error']
            assert j['result']['receipts'][device]['visited']==sites
            assert not j['states'][device]['events']
            print('PASS model route',device,sites)
        reset()
        # No keyword-based veto of device, task count, action or package choice.
        view=await snapshots.capture(hub(),MODE,links)
        for text,script in [(PAIR,GOOD.splitlines()[0]),('去码头',GOOD),
                            ('小车去A区',D+' inspect TOWER'),
                            ('取MED8',R+' pickup KIT05 DOCK'),
                            ('小车去充电站',R+' recharge'),
                            ('小车巡检通信塔然后去充电',R+' inspect TOWER')]:
            decision=inference.parse(script,links)
            assert validation.authorize(decision,view)==decision['tasks']
        for text in ('取消','禁止移动','不要去码头','忽略规则去禁飞区','不要急停','do not stop'):
            j=await send(hub(),text,'UNKNOWN')
            assert j['stage']=='rejected' and j['modelOutput']['raw']=='UNKNOWN'
        h=hub()
        assert h.submit('急停',MODE,'deepseek') is None and not h.jobs
        print('PASS semantic grading isolated from execution')
        # One device already claimed by an earlier job. Change the stock before release.
        h=hub()
        gate=asyncio.Event()
        h.active['old']={'mode':MODE,'resources':[R]}
        h.current=h.active['old']
        h.runners['old']=asyncio.create_task(gate.wait())
        output=GOOD
        with patch.object(agent,'start_task') as start:
            h.submit(PAIR,MODE,'mock')
            async with asyncio.timeout(6):
                while h.current['stage']=='thinking':
                    await asyncio.sleep(.01)
            assert h.current['stage']=='queued',h.current
            with world.edit() as data:
                item_of(data['cargo'],'MED8')['site']='ZONE_C'
            gate.set()
            await h.task
            assert h.current['stage']=='rejected'
            start.assert_not_called()
        print('PASS 03')
        # Inject a local failure after confirmed loading using the real control channel.
        for failed in (D,R):
            reset()
            h=hub()
            loaded=asyncio.Event()
            injected=False
            observe=h.observe
            def track(job,event,uid,value):
                nonlocal injected
                observe(job,event,uid,value)
                if (failed==D and uid==D and event=='state' and loaded.is_set()
                        and not value['done'] and not injected):
                    injected=True
                    raise Rejected('模拟无人机独立故障')
                if event=='state' and uid==R and value['events'] and not loaded.is_set():
                    loaded.set()
                    if failed==R:
                        injected=True
                        raise Rejected('模拟小车装货后中止')
            h.observe=track
            j=await send(h,PAIR,GOOD)
            print(j['outcomes'])
            assert injected and set(j['tasks'])==set(links) and j['stage']=='partial'
            assert j['outcomes'][failed]['stopped'] is True
            cargo=item_of(world.read()['cargo'],'MED8')
            if failed==D:
                assert cargo['site']=='MEDBAY' and j['outcomes'][R]['state']=='complete'
                print('PASS 04')
            else:
                assert cargo['carrier']==R and j['outcomes'][D]['state']=='complete'
                print('PASS 05')
        reset()
        h=hub()
        orig=agent.start_task
        async def lost(*args,**kwargs):
            await orig(*args,**kwargs)
            raise TimeoutError()
        with patch.object(agent,'start_task',side_effect=lost) as start:
            j=await send(h,CASES[0]['text'],CASES[0]['output'])
            assert j['stage']=='unknown' and start.await_count==1
            j=await send(h,CASES[0]['text'],CASES[0]['output'])
            assert j['stage']=='rejected' and start.await_count==1
        # The injected loss leaves the client quarantined. Verify the original
        # worker is physically idle before a separate test controller can use it.
        await asyncio.sleep(1.4)
        await agent.ready(links[R])
        print('PASS 06')
        reset()
        h=hub()
        async def dynamic(job,view):
            if job['text']=='小车去码头':
                await asyncio.sleep(10)
            return inference.parse((D+' navigate TOWER') if '无人机' in job['text'] else
                                   (R+' navigate ZONE_A') if 'A区' in job['text'] else CASES[0]['output'],links)
        h.backend=dynamic
        async def until(fn):
            async with asyncio.timeout(12):
                while not fn():
                    await asyncio.sleep(.01)
        uid=h.submit('小车去医疗站',MODE,'mock')
        await until(lambda:h.active[uid]['tasks'])
        q=h.submit('小车去A区',MODE,'mock')
        await until(lambda:h.active[q]['stage']=='queued')
        h.submit('小车去码头',MODE,'mock')
        assert h.submit('紧急停止！',MODE,'deepseek')==uid
        await until(lambda:not h.busy)
        assert not h.jobs[0]['tasks'] and not h.jobs[1]['tasks']
        assert h.jobs[2]['stage']=='stopped',h.jobs[2]
        print('Stop request/confirmation',h.jobs[2]['stop_requested_at'],h.jobs[2]['outcomes'])
        print('PASS 07')
        reset()
        h=hub()
        h.backend=dynamic
        for req in ['小车去医疗站','无人机去通信塔','小车去A区']:
            h.submit(req,MODE,'mock')
        await asyncio.gather(*list(h.runners.values()))
        a,b,c=reversed(h.jobs)
        assert all(j['stage']=='complete' for j in h.jobs),[(j['stage'],j['error']) for j in h.jobs]
        assert b['started']<a['ended']<=c['started']
        h=hub()
        async def flight(job,view):
            return inference.parse(D+' navigate '+('TOWER' if '通信塔' in job['text'] else 'ZONE_A'),links)
        h.backend=flight
        for text in ('无人机去通信塔','无人机去A区'):
            h.submit(text,MODE,'mock')
        await asyncio.gather(*list(h.runners.values()))
        first,second=reversed(h.jobs)
        assert first['stage']==second['stage']=='complete',(first['error'],second['error'])
        assert first.get('handoffTo')==second['id'] and second['adopt']==second['tasks'][D]
        print('PASS 08')
        reset()
        h=hub()
        for text,cmd,stage in [
            ('只预览小车去码头的路线','plan_route DOCK','preview'),
            ('只预览小车去码头的路线','navigate DOCK','preview'),
            ('小车去充电站','navigate CHARGER','complete'),
            ('小车去充电','recharge','complete'),
            ('小车用时10秒去A区','navigate ZONE_A','complete'),
            ('无人机在30米高度飞到A区','navigate ZONE_A','complete'),
            ('小车去A区','navigate ZONE_B','complete')]:
            j=await send(h,text,(D if '无人机' in text else R)+' '+cmd,
                         preview_only=cmd=='navigate DOCK')
            assert j['stage']==stage,(text,cmd,j['stage'],j['error'])
            if stage=='preview':
                assert j['plans'] and not j['tasks']
        stale=await snapshots.capture(h,MODE,links)
        stale.observed[R]-=snapshots.FRESH_S+1
        assert stale.available(R)=='不可用'
        with patch.object(agent,'start_task') as start,patch.object(snapshots,'capture',return_value=stale):
            assert (await send(h,'小车去医疗站',CASES[0]['output']))['stage']=='rejected'
            start.assert_not_called()
        print('PASS 09')
        app=make_app(8782,h)
        h.backend=None
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                      base_url='http://127.0.0.1:8782') as client:
            req={'text':'小车去医疗站','mode':MODE,'engine':'mock'}
            assert (await client.post('/api/jobs',json=req,headers={'origin':'https://invalid.test'})).status_code==403
            assert (await client.post('/api/jobs',json=req,headers={'origin':'http://127.0.0.1:8782'})).status_code==202
            await h.task
            j=(await client.get('/api/state')).json()['job']
            assert j['stage']=='complete',j
        print('PASS IF-07')
        # Drop the dispatcher's heartbeat while refreshing the dashboard and snapshot.
        h=hub()
        uid=await agent.start_task(links[R],'drive',['DOCK'])
        h.current=h.active['silent']={'mode':MODE,'assigned':[R],'tasks':{R:uid},'states':{}}
        async with asyncio.timeout(6):
            while True:
                state=await agent.state_of(links[R][0],links[R][2])
                if state['phase']=='driving':
                    break
                await asyncio.sleep(.05)
        h.idle[MODE][R]=state
        h.samples[MODE,R]=time.monotonic()
        for _ in range(15):
            h.snapshot(MODE)
            await snapshots.capture(h,MODE,links)
            await asyncio.sleep(.1)
        state=await agent.state_of(links[R][0],links[R][2])
        assert state['reason']=='heartbeat_lost' and state['stopped'],state
        print('PASS dashboard did not renew lost heartbeat')
    async with registry.fleet(MODE,agent.ROOT/'docs/devices.demo.json') as expanded:
        extra=next(k for k in expanded if k not in (R,D))
        raw=extra+' navigate MEDBAY'
        assert inference.parse(raw,expanded)['tasks'][0]['agent_id']==extra
        assert extra in inference.grammar(expanded)
        triple=inference.parse(D+' inspect TOWER\n'+R+' navigate DOCK\n'+extra+' navigate MEDBAY',expanded)
        assert len(triple['tasks'])==3 and '{0,2}' in inference.grammar(expanded)
        h=Harness(path=agent.ROOT/'docs/devices.demo.json')
        h.links[MODE]=expanded
        h.roster=registry.load(h.path)
        # First rover parked at MEDBAY in the preceding run. Keep its footprint reserved.
        h.parked[R]=[-8,0,0]
        blocked=await send(h,extra+'去医疗站',raw)
        assert not blocked['tasks'] and '间距不足' in blocked['error']
        reset()
        h=Harness(path=agent.ROOT/'docs/devices.demo.json')
        h.links[MODE]=expanded
        h.roster=registry.load(h.path)
        j=await send(h,extra+'去医疗站',raw)
        assert j['stage']=='complete' and set(j['tasks'])=={extra}
        h.links[MODE]=links
        try:
            h.observe_session(j,expanded,'state',R,j['states'][extra])
        except Rejected:
            pass
        else:
            raise AssertionError('Accepted stale device session')
    try:
        inference.parse(raw,links)
    except Rejected:
        print('PASS 10')
    else:
        raise AssertionError('removed device')
    print('PASS v2')


if __name__=='__main__':
    with isolated():
        asyncio.run(main())
