"""Two real stdio rover simulators. No network, cloud calls or Gazebo motion."""
import asyncio
import httpx
from harness_v2.scheduler import Harness
from harness_v2.inference import parse
from scenario_test import isolated
from web_api import make_app
import registry

MODE='dry-run'
R1,R2='rover-01','rover-02'


async def until(predicate):
    async with asyncio.timeout(15):
        while not predicate():
            await asyncio.sleep(.01)


async def test():
    seen=[]
    async def fixed(job,view):
        seen.append(job['text'])
        return parse(job['text'],view.links)
    path=registry.ROOT/'docs/devices.demo.json'
    h=Harness(path=path,backend=fixed)
    try:
        await h.start((MODE,))
        await until(lambda:len(h.links[MODE])==3)
        def send(raw):
            key=h.submit(raw,MODE,'lfm3')
            return h.active[key],h.runners[key]
        # The second rover is in the way at (-6,0). An idle vehicle has no release time.
        blocked,t=send(R1+' navigate MEDBAY')
        await t
        assert blocked['stage']=='rejected' and '间距不足' in blocked['error'] and not blocked['tasks']
        # It now leaves that point. Recheck when it is parked away from the shared road.
        leader,a=send(R2+' navigate CHARGER')
        await until(lambda:leader['tasks'])
        follower,b=send(R1+' navigate MEDBAY')
        await until(lambda:follower.get('waitingFor')==R2 or b.done())
        assert not b.done() and not follower['tasks'],follower
        await asyncio.wait_for(asyncio.gather(a,b),30)
        assert leader['stage']==follower['stage']=='complete',(leader['error'],follower['error'])
        assert follower['started']>=leader['ended']
        assert len(seen)==3 and follower['states'][R1]['visited']==['MEDBAY']
        print('PASS parked footprint -> reservation wait -> recheck -> release, one inference per request')
        # Stopping the waiting job must never cancel its blocker. Global stop then stops both.
        leader,a=send(R2+' navigate BASE')
        await until(lambda:leader['tasks'])
        follower,b=send(R1+' navigate BASE')
        await until(lambda:follower.get('waitingFor')==R2 or b.done())
        assert not b.done(),follower
        await h.stop(follower['id'],False)
        await b
        assert not a.done() and not follower['tasks']
        follower,b=send(R1+' navigate BASE')
        await until(lambda:follower.get('waitingFor')==R2 or b.done())
        assert not b.done()
        base='http://127.0.0.1:8782'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app(8782,h)),
                                      base_url=base,headers={'Origin':base}) as client:
            assert (await client.post('/api/stop',json={})).status_code==202
        await asyncio.wait_for(asyncio.gather(a,b),15)
        assert leader['stage']==follower['stage']=='stopped'
        assert leader['outcomes'][R2]['stopped'] and not follower['tasks']
        print('PASS cancel waiter alone and id-independent IF-07 global stop')
    finally:
        await h.close()


if __name__=='__main__':
    with isolated():
        asyncio.run(test())
