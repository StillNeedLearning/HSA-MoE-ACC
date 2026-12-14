"""Run local IF-07 regression or a headless two-device campus demonstration."""
import argparse
import asyncio
import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager, ExitStack
import httpx
import agent
import bench_lfm3
import check_console
from check_v2 import D,R,PAIR,GOOD
from harness_v2 import inference
from harness_v2.scheduler import Harness
from operations import World,item_of
from scenario_test import isolated

ROOT=agent.ROOT
OUT=ROOT/'benchmarks/harness-v2'


@contextmanager
def service(*args):
    with subprocess.Popen(args,cwd=ROOT) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=50)


def web():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    with service(ROOT/'campus-v2','--port',str(port)) as proc:
        deadline=time.monotonic()+28
        with httpx.Client(trust_env=False) as client:
            while True:
                assert proc.poll() is None
                if time.monotonic()>deadline:
                    raise TimeoutError('No MCP registry')
                try:
                    state=client.get(f'http://127.0.0.1:{port}/api/state?mode=dry-run').raise_for_status().json()
                    if state['registryReady'] and all(d['online'] for d in state['devices'].values()):
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(.2)
        # After cancellation the car can be within centimetres of MEDBAY.
        # Use distant targets so the three-sample trajectory assertion is meaningful.
        check_console.check(port,False,final_text='小车去C区，同时让无人机去A区。')


async def simulation(model):
    async def fixed(job,view):
        job['modelOutput']={'raw':GOOD}
        return inference.parse(GOOD,view.links)

    hub=Harness(backend=fixed)
    mode='sitl'
    async def check(text,engine,label):
        hub.submit(text,mode,engine)
        await asyncio.wait_for(hub.task,210)
        await asyncio.sleep(0)
        j=hub.current
        j['inventory']=World(mode).read()
        (OUT/(label+'.json')).write_text(json.dumps(j,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
        print(label,j['stage'],j.get('error'),j.get('result'),flush=True)
        assert j['stage']=='complete' and set(j['tasks'])=={D,R}
        assert all(len(j['tracks'][k])>=3 and j['states'][k]['done'] for k in (D,R))
        assert j['result']['moving_overlap_s']>0
        assert j['states'][R]['stopped'] and not j['states'][D]['armed']
        assert not j['states'][D]['in_air']
        return j

    with service(ROOT/'run-x500','--headless') as sim, ExitStack() as stack:
        try:
            await hub.start()
            async with asyncio.timeout(45):
                while True:
                    assert sim.poll() is None
                    s=hub.snapshot(mode)
                    if s['registryReady'] and all(d['online'] for d in s['devices'].values()):
                        break
                    await asyncio.sleep(.25)
            await asyncio.sleep(3)
            gcs=stack.enter_context(service(ROOT/'.runtime/venv/bin/python','-B',ROOT/'tools/check_sitl_gcs.py'))
            await asyncio.sleep(9)
            assert sim.poll() is None and gcs.poll() is None
            j=await check(PAIR,'mock','sitl-fixed')
            assert item_of(j['inventory']['cargo'],'MED8')['site']=='MEDBAY'
            assert [e['event'] for e in j['states'][R]['events']]==['pickup','unload']
            assert j['states'][D]['visited']==['TOWER']
            if model:
                hub.backend=None
                async with bench_lfm3.isolated_server():
                    assert sim.poll() is None and gcs.poll() is None
                    j=await check('无人机飞到A区，同时小车去C区。','lfm3','sitl-lfm3')
                    assert j['states'][D]['visited']==['ZONE_A']
                    assert j['states'][R]['visited']==['ZONE_C']
            print('PASS Gazebo + PX4 SITL',flush=True)
        finally:
            await hub.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--sitl',action='store_true')
    p.add_argument('--model',action='store_true')
    args=p.parse_args()
    os.environ.pop('DEEPSEEK_API_KEY',None)
    OUT.mkdir(exist_ok=True)
    with isolated():
        if args.sitl:
            asyncio.run(simulation(args.model))
        else:
            web()
