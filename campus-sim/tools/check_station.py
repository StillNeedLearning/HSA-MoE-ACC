"""Dispatch the user's tower/clinic then charge sequence in an isolated inventory."""
import asyncio
import sys
from console_server import Console
from scenario_test import isolated
from trip import PADS
from layout import SITES
from math import dist

async def check(mode):
    hub = Console()
    await hub.start()
    async def batch(*texts):
        jobs = []
        for text in texts:
            hub.submit(text,mode,'mock')
            jobs.append(hub.current)
        last = None
        async with asyncio.timeout(190):
            while hub.busy:
                progress = [(j['stage'],[(s['phase'],s['target']) for s in j['states'].values()]) for j in jobs]
                if progress!=last:
                    print(progress,flush=True)
                    last = progress
                await asyncio.sleep(.1)
        for j in jobs:
            print(j['text'], j['stage'], j['error'], j.get('result'),flush=True)
            assert j['stage']=='complete',j['error']
        return jobs
    try:
        async with asyncio.timeout(40):
            while not (hub.snapshot(mode)['registryReady'] and all(d['online'] for d in hub.snapshot(mode)['devices'].values())):
                await asyncio.sleep(.15)
        air,car,ac,cc=await batch('无人机巡检通信塔','小车去医疗站','无人机去充电','小车去充电')
        assert air['result']['visited']==['TOWER'] and air['result']['handoff']
        assert [e['event'] for e in air['result']['events']]==['inspect']
        assert car['result']['visited']==['MEDBAY']
        assert ac['plans']['drone-01'][0]['points_m'][0][:2]==[0,8]
        assert dist(cc['plans']['rover-01'][0]['points_m'][0][:2],SITES['MEDBAY'])<.11
        for j in (ac,cc):
            assert j['result']['visited']==['CHARGER'] and j['result']['sim_battery_pct']==100
        print('PASS direct to charger, no BASE, one flight, both fully charged',flush=True)
        if mode=='dry-run':
            a,c=await batch('无人机返回基地','小车回家')
            assert a['result']['visited']==c['result']['visited']==['BASE']
            assert a['plans']['drone-01'][0]['points_m'][0]==list(PADS['CHARGER'])
            j,=await batch('无人机巡检通信塔')
            assert j['result']['visited']==['TOWER'] and not j['result']['armed']
            assert Console().parked['drone-01'][:2]==list(PADS['TOWER'][:2])
            j,=await batch('无人机巡检A区然后返回基地')
            assert j['result']['visited']==['ZONE_A','BASE']
            assert j['plans']['drone-01'][0]['points_m'][0]==list(PADS['TOWER'])
            print('PASS standby, restart away from home and explicit returns')
    finally:
        await hub.close()

if __name__=='__main__':
    with isolated():
        asyncio.run(check('sitl' if '--sitl' in sys.argv else 'dry-run'))
