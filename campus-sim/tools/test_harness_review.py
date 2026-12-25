"""Regression cases from the ten V2 design decisions. Offline, no model or vehicle."""
import asyncio
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from drone_api import status_path as drone_path
from rover_drive import status_path as rover_path
from harness_v2 import inference, traffic, receipts, validation, world
from parallel import Rejected
from harness_v2.scheduler import Harness
from scenario_test import isolated
import bench_v2
import registry

D,R='drone-01','rover-01'


class Review(unittest.TestCase):
    def test_base_and_energy_contract(self):
        v=bench_v2.snapshot(dict(battery=[15,6]))
        stable,_=v.context()
        self.assertNotIn('BASE',stable.splitlines()[0])
        self.assertEqual(stable.count('基地BASE='),2)
        for uid in (R,D):
            for action in ('navigate BASE','plan_route DOCK','recharge','recharge ; navigate DOCK'):
                validation.authorize(inference.parse(uid+' '+action,v.links),v)
            for action in ('navigate DOCK','navigate DOCK BASE','navigate BASE ; inspect TOWER'):
                with self.assertRaises(Rejected):
                    validation.authorize(inference.parse(uid+' '+action,v.links),v)
            self.assertEqual(v.available(uid),'低电量')

    def test_sequence_invalid_suffix_is_never_dropped(self):
        v=bench_v2.snapshot(dict(battery=[90,90]))
        for raw in ('navigate DOCK ;','navigate DOCK ; unknown','recharge ; '*4+'recharge',
                    'recharge ; plan_route DOCK','pickup MED8 DOCK ; unload BOX1 ZONE_C',
                    'pickup KIT05 DOCK\n'+D+' pickup KIT05 DOCK'):
            with self.assertRaises(Rejected):
                validation.authorize(inference.parse(R+' '+raw,v.links),v)
        self.assertTrue(all(item['carrier'] is None for item in v.cargo))

    def test_independent_benchmark(self):
        subprocess.run([sys.executable,'-B','-c',
            "import bench_v2,sys; assert not {'agent','console_server','offline_demo','web_api'} & sys.modules.keys()"],
            cwd=Path(__file__).parent,check=True)

    def test_isolated_status(self):
        with isolated():
            paths=drone_path('dry-run'),rover_path('dry-run')
            live=drone_path('sitl'),rover_path('sitl')
            with isolated():
                self.assertEqual(live,(drone_path('sitl'),rover_path('sitl')))
                self.assertNotEqual(paths[0],drone_path('dry-run'))
                self.assertNotEqual(paths[1],rover_path('dry-run'))

    def test_exact_controls(self):
        with isolated():
            hub=Harness()
            for text in ('请让无人机返回基地。','小车返航','rover-01 回基地'):
                self.assertTrue(hub.direct_control(text))
            with patch.object(hub,'emergency_stop') as stop:
                for text in ('立即急停','请让小车紧急停止！','emergency_stop'):
                    hub.submit(text,'dry-run','deepseek')
                self.assertEqual(stop.call_count,3)
            for text in ('不要急停','小车先去医疗站再返航','如果无人机回基地，小车怎么办'):
                self.assertFalse(hub.direct_control(text))

    def test_payload_is_unbiased(self):
        view=bench_v2.snapshot(dict(battery=[90,90]))
        for local in (True,False):
            template=None
            for text in ('小车绕过大楼去码头','小车去故障点巡检','小车不要走近路','先规划路线然后去码头','不要急停'):
                req=inference.request(view,text,local)
                self.assertEqual([m['role'] for m in req['messages']],['system','user'])
                self.assertTrue(req['messages'][1]['content'].endswith(text))
                req['messages'][1]['content']=req['messages'][1]['content'][:-len(text)]
                self.assertNotIn('return_home',str(req))
                self.assertEqual(template or req,req)
                template=req

    def test_crossing_between_samples(self):
        watch=traffic.Watch()
        def pose(x,y):
            return {R:(False,(x,0,0)),D:(True,(0,y,0))}
        self.assertFalse(list(watch.risks(pose(-1,-1),0)))
        self.assertTrue(list(watch.risks(pose(1,1),.2)))
        watch=traffic.Watch()
        list(watch.risks(pose(-1,-3),0))
        self.assertFalse(list(watch.risks(pose(1,-1),.2,predict=False)))


class LiveReview(unittest.IsolatedAsyncioTestCase):
    async def test_inference_is_once_even_if_input_state_expires(self):
        with isolated():
            first=bench_v2.snapshot(dict(battery=[80,90]))
            second=bench_v2.snapshot(dict(battery=[80,6]))
            async def one(job,view):
                view.observed[R]-=world.FRESH_S+1
                return inference.parse(R+' navigate DOCK',view.links)
            h=Harness(backend=AsyncMock(side_effect=one))
            job=dict(mode='dry-run',engine='lfm3',text='小车去码头')
            with patch.object(world,'capture',side_effect=[first,second]) as capture:
                with self.assertRaisesRegex(Rejected,'电量'):
                    await h.decide(job,first.links)
            self.assertEqual(capture.await_count,2)
            h.backend.assert_awaited_once()
            self.assertTrue(job['state_changed'])
            self.assertEqual(job['recheck']['devices'][R]['status'],'低电量')

    async def test_interrupted_stop_never_claims_confirmation(self):
        with isolated():
            hub=Harness()
            session=AsyncMock()
            session.call_tool.side_effect=asyncio.CancelledError()
            link=(session,None,dict(agent_id=R))
            hub.links['dry-run'][R]=link
            job=dict(mode='dry-run',outcomes={R:dict(state='stopped')},tasks={R:'running'})
            with self.assertRaises(asyncio.CancelledError):
                await receipts.confirm_stop(hub,job,R,link)
            self.assertEqual(job['outcomes'][R]['state'],'unknown')
            self.assertIn(('dry-run',R),hub.quarantine)

    async def test_decision_uses_session_after_queue_wait(self):
        with isolated():
            hub=Harness(backend=AsyncMock(return_value={'refusal':'UNKNOWN'}))
            old,new=object(),object()
            hub.links['dry-run'][R]=old
            async def intercept(job,links):
                self.seen=links[R]
                raise asyncio.CancelledError()
            async with hub.decisions:
                hub.submit('小车去码头','dry-run','lfm3')
                await asyncio.sleep(0)
                hub.links['dry-run'][R]=new
            with patch.object(hub,'decide',intercept):
                await hub.task
            self.assertIs(self.seen,new)

    async def test_monitor_failure_does_not_silently_disable_guard(self):
        with isolated():
            hub=Harness()
            job=dict(outcomes={R:dict(state='running')})
            task=asyncio.create_task(asyncio.sleep(12))
            hub.motion['sitl',R]=job,task
            with patch.object(traffic,'positions',side_effect=RuntimeError('monitor lost')):
                watch=asyncio.create_task(hub.watch_traffic('sitl'))
                try:
                    await asyncio.sleep(.04)
                    self.assertTrue(task.cancelling())
                    self.assertIn('reason',job['outcomes'][R])
                finally:
                    task.cancel()
                    watch.cancel()
                    await asyncio.gather(task,watch,return_exceptions=True)

    async def test_state_endpoint_survives_single_telemetry_exception(self):
        with isolated():
            hub=Harness()
            hub.roster=registry.load(validate_launchers=False)
            links=bench_v2.snapshot(dict(battery=[90,90])).links
            hub.links['sitl']=links
            def sample(uid):
                if uid==D:
                    raise TimeoutError()
                return dict(position=[2,2,0],speed=0,channels=[0]*4)
            hub.monitor=type('Sensors',(),dict(sample=staticmethod(sample)))()
            state=hub.snapshot('sitl')
            self.assertFalse(state['devices'][D]['online'])
            self.assertTrue(state['devices'][R]['online'] and state['registryReady'])

    async def test_lost_telemetry_only_stops_affected_device(self):
        with isolated():
            hub=Harness()
            hub.roster=registry.load(validate_launchers=False)
            hub.monitor=type('Sensors',(),{'sample':lambda self,k:None if k==D else {'position':[3,1,0]}})()
            tasks={u:asyncio.create_task(asyncio.sleep(12)) for u in (D,R)}
            for uid,task in tasks.items():
                hub.motion['sitl',uid]=dict(outcomes={uid:dict(state='running')}),task
            watch=asyncio.create_task(hub.watch_traffic('sitl'))
            try:
                await asyncio.sleep(.04)
                self.assertTrue(tasks[D].cancelling())
                self.assertFalse(tasks[R].cancelling())
            finally:
                for t in [watch,*tasks.values()]:
                    t.cancel()
                await asyncio.gather(watch,*tasks.values(),return_exceptions=True)
