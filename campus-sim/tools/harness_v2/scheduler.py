"""V2 scheduler shared by IF-07 and the local simulation CLI."""
import asyncio
import re
import time
from uuid import uuid4

import device_io as agent
from dispatch_runtime import Runtime
from .devices import transport
from operations import World, stops
from parallel import require, Rejected
from . import inference, receipts, validation, world, traffic
from device_id import DEVICE_ID

# Full commands only. Do not use substring matches or parse arbitrary instructions.
DEVICE = r'(?:小车|无人机|'+DEVICE_ID+r')'
HOME = re.compile(r'(?:请\s*)?(?:让|派)?\s*('+DEVICE+r')\s*(?:回家|返航|回基地|返回基地|回车位|前往基地|返回车位)[。！! ]*',re.I)
EMERGENCY = re.compile(
    r'(?:请\s*)?(?:立即|马上)?\s*(?:让\s*)?(?:全局|全部|所有设备|'+DEVICE+r')?\s*'
    r'(?:立即|马上)?\s*(?:急停|紧急停止|紧急停车|紧急制动|stop|emergency[ _-]?stop)[。！! ]*',re.I)


async def pair_ready(origin):
    proc=await asyncio.create_subprocess_exec(agent.ROOT/'.runtime/venv/bin/python','-B',
                                             agent.ROOT/'tools/pair_ready.py',*map(str,origin))
    try:
        async with asyncio.timeout(42):
            require(await proc.wait()==0,'双机仿真预检失败')
    finally:
        if proc.returncode is None:
            proc.terminate()
            await proc.wait()


class Harness(Runtime):
    allow_partial=True
    supports_preview=True

    def direct_control(self,text):
        return isinstance(text,str) and len(text)<=400 and bool(HOME.fullmatch(text.strip()))

    def submit(self,text,mode,engine,*,preview_only=False):
        if isinstance(text,str) and len(text)<=400 and EMERGENCY.fullmatch(text.strip()):
            self.emergency_stop()
            # A control signal never becomes a queued inference job.
            return next(iter(self.active),None)
        return super().submit(text,mode,engine,preview_only=preview_only)


    def __init__(self,*args,backend=None,**kwargs):
        super().__init__(*args,**kwargs)
        self.backend=backend
        self.samples={}
        self.quarantine=set()
        self.launch_lock=asyncio.Lock()
        self.motion={}
        self.watchers={}

    def stop_motion(self,mode,uid,reason):
        entry=self.motion.get((mode,uid))
        if not entry:
            return
        job,task=entry
        report=job['outcomes'][uid]
        if task.done() or task.cancelling() or report['state'] not in ('running','submitting'):
            return
        report['reason']=reason
        job.setdefault('stop_requested_at',time.time())
        self.log(reason,'warn')
        task.cancel()

    async def watch_traffic(self,mode):
        watch=traffic.Watch()
        while True:
            active=[uid for m,uid in self.motion if m==mode]
            try:
                poses=traffic.positions(self,mode,fresh=True)
                if mode=='sitl':
                    for uid in active:
                        if uid not in poses:
                            self.stop_motion(mode,uid,f'{uid} 实时遥测中断，请求停止')
                for a,b,gap in watch.risks(poses,time.monotonic(),predict=mode=='sitl'):
                    for uid in (a,b):
                        reason=f'{a} 与 {b} 有碰撞风险，间距 {gap:.2f} m，停止 {uid}'
                        self.stop_motion(mode,uid,reason)
            except Exception as exc:
                for uid in active:
                    self.stop_motion(mode,uid,f'避碰监测异常 {type(exc).__name__}，停止 {uid}')
                watch=traffic.Watch()
            await asyncio.sleep(.1 if mode=='sitl' else .05)

    async def execute(self,job,links,calls):
        mode=job['mode']
        if mode not in self.watchers:
            self.watchers[mode]=asyncio.create_task(self.watch_traffic(mode))
        try:
            await receipts.execute_all(self,job,links,calls)
        finally:
            for c in calls:
                self.motion.pop((mode,c['agent_id']),None)
            if not any(m==mode for m,_ in self.motion):
                watcher=self.watchers.pop(mode,None)
                if watcher:
                    watcher.cancel()
                    await asyncio.gather(watcher,return_exceptions=True)

    def owner(self,mode,device):
        # Suppress idle heartbeat polling for a task with an unconfirmed outcome.
        if (mode,device) in self.quarantine:
            return {'tasks':{}}
        return super().owner(mode,device)

    async def stop(self,job_id,emergency):
        if isinstance(job_id,str) and job_id in self.active:
            requested=time.time()
            for uid,job in self.active.items():
                if emergency or uid==job_id:
                    job.setdefault('stop_requested_at',requested)
        await super().stop(job_id,emergency)

    def observe(self,job,event,device,value):
        if event=='state':
            if device in job['tasks']:
                require(value.get('task_id')==job['tasks'][device],'状态任务号不匹配')
            self.samples[job['mode'],device]=time.monotonic()
        if event=='accepted':
            job['outcomes'][device].update(state='running',task_id=value,accepted_at=time.time())
        super().observe(job,event,device,value)

    def observe_session(self,job,links,event,device,value):
        require(self.links[job['mode']].get(device) is links[device],'已注销的设备会话')
        self.observe(job,event,device,value)

    async def transfer(self,job,link,state):
        """Only transfer to a queued single flight. Never retry an ambiguous submission."""
        # An ongoing flight must not wait behind a long preflight and lose its heartbeat.
        if self.launch_lock.locked():
            return False
        async with self.launch_lock:
            return await self.transfer_locked(job,link,state)

    async def transfer_locked(self,job,link,state):
        uid=state['agent_id']
        if job.get('stopping') or job.get('recall') or 'steps' in job or len(job['calls'])!=1:
            return False
        successor=next((other for other in self.active.values() if other is not job
                        and uid in other.get('resources',())),None)
        if (not successor or successor['stage']!='queued' or successor.get('stopping') or successor.get('waitingFor')
                or 'steps' in successor or successor.get('preview_only')
                or successor['tool'] not in ('navigate','inspect','recharge')):
            return False
        call=successor['calls'][0]
        options=self.options(successor,call,link)
        if options['home'] or call['args'].get('sites')==['BASE']:
            return False
        options.update(via=state['target'],previous=state['task_id'])
        token=agent.trips.set({uid:options})
        observer=agent.observer.set(lambda *a:self.observe_session(successor,{uid:link},*a))
        try:
            try:
                await agent.prepare(link,call)
                self.check_active(successor,{uid:link})
                traffic.check(self,successor,handoff=True)
            except Rejected:
                return False
            if successor['id'] not in self.active:
                return False
            try:
                ack=await agent.start_task(link,call['tool'],agent.stops(call['tool'],call['args']),call['args'])
            except (asyncio.CancelledError,Exception):
                self.quarantine.add((job['mode'],uid))
                successor['uncertain']=uid
                raise
            if successor.get('stopping') or successor['id'] not in self.active:
                self.quarantine.add((job['mode'],uid))
                await agent.stop_session(link)
                return False
            successor.update(adopt=ack,departure=options)
            job['handoffTo']=successor['id']
            return True
        finally:
            agent.observer.reset(observer)
            agent.trips.reset(token)

    def snapshot(self,mode):
        data=super().snapshot(mode)
        data['cargo']=World(mode).read()['cargo']
        for uid,item in data['devices'].items():
            if (mode,uid) in self.quarantine:
                item.update(alert=True,phase='unknown')
            elif self.idle[mode].get(uid,{}).get('state')=='error':
                item.update(alert=True,phase='failed')
        data['registryReady']=not self.invalid and not self.reloading and any(
            d['online'] and not d['alert'] for d in data['devices'].values())
        return data

    async def observe_world(self,job,links,label):
        mode=job['mode']
        view=await world.capture(self,mode,links)
        job[label]=view.revision()
        self.cargo[mode]=view.cargo
        for uid in set(view.links)-view.busy:
            self.idle[mode][uid]=view.states[uid]
            self.samples[mode,uid]=view.observed[uid]
        return view

    async def decide(self,job,links):
        text=job['text']
        view=await self.observe_world(job,links,'snapshot')
        # Explicit standalone recall is an operator control, never added to a model plan.
        home=HOME.fullmatch(text)
        if home:
            who=home[1].lower()
            ids=[k for k,l in view.links.items() if who==k or
                 (who=='无人机' and l[2]['can_fly']) or (who=='小车' and l[2].get('roads_only'))]
            require(len(ids)==1,'请指定唯一设备')
            uid=ids[0]
            decision={'tasks':[dict(agent_id=uid,tool='navigate',args={'sites':['BASE']})]}
            job['operator']='navigate_base'
        elif self.backend:
            decision=await self.backend(job,view)
        elif job['engine']=='mock':
            from offline_demo import simulate
            decision=simulate(text,view)
        else:
            decision=await inference.infer(job,view,self.key)
        job['decision']=decision
        # The input snapshot describes the model's evidence. Never extend a sensor
        # timestamp to cover inference latency. Authorize against a new observation.
        if not home:
            view=await self.observe_world(job,view.links,'recheck')
            job['state_changed']=job['snapshot']['state']!=job['recheck']['state']
        calls=validation.authorize(decision,view)
        if job.get('preview_only'):
            # Even a model returning motion commands only gets a route read.
            routes={}
            for c in calls:
                routes.setdefault(c['agent_id'],[]).extend(stops(c['tool'],c['args']))
            preview=[dict(agent_id=u,tool='plan_route',args={'sites':sites}) for u,sites in routes.items()]
            calls=validation.authorize({'tasks':preview},view)
        job.update(calls=calls,tool='plan_route' if calls[0]['tool']=='plan_route'
                   else 'parallel' if len(calls)>1 else calls[0]['tool'])
        if len(calls)>len({c['agent_id'] for c in calls}):
            job.update(steps=[],tool='sequence')
        return calls

    def options(self,job,call,link):
        _,home=transport(call,link)
        if job['engine']=='mock' and self.backend is None and not job.get('operator'):
            from offline_demo import return_requested
            home=return_requested(job,call,link)
        uid=call['agent_id']
        if job['mode']=='sitl':
            live=self.monitor.sample(uid) if self.monitor else None
            require(live,'Gazebo 设备未在线，未派单')
            origin=live['position']
        else:
            origin=self.parked.get(uid,link[2].get('home_m',[0,0,0]))
        options=dict(origin=origin[:2],home=home)
        if not link[2]['can_fly'] and traffic.reserve_pad(self,job):
            options['avoid_pad']=True
        return options

    def check_active(self,job,links):
        require(not self.stopping and not job.get('stopping'),'已中止')
        for c in job['calls']:
            uid=c['agent_id']
            require(self.links[job['mode']].get(uid) is links[uid],'设备会话已变化')
            require((job['mode'],uid) not in self.quarantine,'上次停止未确认，需核对设备状态')

    async def preflight(self,job,links,calls):
        require(not job.get('preview_only'),'只读预览不能执行')
        self.check_active(job,links)
        uids=[c['agent_id'] for c in calls]
        job.update(stage='planning',assigned=uids,started=time.time())
        for call in job['calls']:
            uid=call['agent_id']
            agent.trips.get()[uid]=self.options(job,call,links[uid])
        for call in calls:
            uid=call['agent_id']
            await agent.prepare(links[uid],call)
        paths=job['plans']
        traffic.check(self,job)
        if job['mode']=='sitl' and len(calls)>1:
            air=next(k for k in uids if links[k][2]['can_fly'])
            await pair_ready(agent.trips.get()[air]['origin'])
        # Re-read immediately before the batch. Do not assign a subset on failure.
        for c in calls:
            uid=c['agent_id']
            await agent.ready(links[uid])
            state=await agent.state_of(links[uid][0],links[uid][2])
            agent.preflight(links[uid][2],state,c['tool'],c['args'],
                                   [leg['length_m'] for leg in paths[uid]])
            if job['mode']=='sitl':
                require(self.monitor and self.monitor.sample(uid),'Gazebo 设备离线')
        self.check_active(job,links)
        traffic.check(self,job)

    async def reserve(self,job,links,calls):
        while True:
            try:
                async with self.launch_lock:
                    await self.preflight(job,links,calls)
                return
            except traffic.Occupied as conflict:
                # No task was sent. Do not keep a phantom reservation or hold the launch lock.
                job.update(stage='queued',assigned=[],plans={},waitingFor=conflict.uid)
                for field in ('started','planned_gap_m','clearance_m'):
                    job.pop(field,None)
                self.log(str(conflict))
                await asyncio.wait([conflict.runner])
                job.pop('waitingFor',None)
                self.check_active(job,links)
                require((job['mode'],conflict.uid) not in self.quarantine,
                        '前车位置未确认，无法释放路线')
                # Loop back through MCP planning, battery, stock and parking checks.
                # The model decision remains unchanged.

    async def run_batch(self,job,links,batch):
        job['calls']=batch
        self.check_active(job,links)
        wire=[transport(c,links[c['agent_id']])[0] for c in batch]
        if job.get('adopt'):
            require(not job.get('preview_only') and 'steps' not in job,'不支持接续')
            job.update(stage='running',assigned=[wire[0]['agent_id']],started=time.time())
            agent.trips.get()[wire[0]['agent_id']]=job['departure']
        else:
            await self.reserve(job,links,wire)
        await self.execute(job,links,wire)
        if 'planned_gap_m' in job:
            job['result']['planned_gap_m']=job['planned_gap_m']

    async def run_sequence(self,job,links,calls):
        batches=validation.batches(calls)
        job['step_count']=len(batches)
        for n,batch in enumerate(batches,1):
            if n>1:
                job.update(stage='planning',assigned=[],plans={},tasks={},states={},outcomes={},result={})
                for key in ('planned_gap_m','clearance_m'):
                    job.pop(key,None)
                agent.trips.get().clear()
            job.update(step=n,calls=batch,subtasks={c['agent_id']:uuid4().hex for c in batch})
            self.check_active(job,links)
            fresh=await self.observe_world(job,links,'step_snapshot')
            # Includes any queued device that could not be checked until now.
            remaining=[call for step in batches[n-1:] for call in step]
            validation.authorize({'tasks':remaining},fresh)
            await self.run_batch(job,links,batch)
            job['steps'].append({k:job[k] for k in ('step','calls','tasks','subtasks','stage',
                                                     'step_snapshot','outcomes','result')})
            if job['stage']!='complete' or job.get('recall') or job.get('stopping'):
                if n>1 and job['stage']=='failed':
                    job['stage']='partial'
                break

    async def run(self,job):
        links={}
        observer=agent.observer.set(lambda *a:self.observe_session(job,links,*a))
        trips=agent.trips.set({})
        transfer=agent.handoff.set(lambda link,state:self.transfer(job,link,state))
        try:
            async with self.decisions:
                # Bind sessions at the start of this inference, not before earlier requests.
                links.update(self.links[job['mode']])
                calls=await self.decide(job,links)
                job['subtasks']={c['agent_id']:uuid4().hex for c in calls}
                resources={c['agent_id'] for c in calls}
                resources.update('cargo:'+c['args']['cargo_id'] for c in calls if 'cargo_id' in c['args'])
                waiters=[self.runners[k] for k,j in self.active.items()
                         if j is not job and resources.intersection(j.get('resources',()))]
                job['resources']=sorted(resources)
            if waiters:
                job['stage']='queued'
                await asyncio.wait(waiters)
            if job.get('uncertain'):
                job.update(stage='unknown',error='接续任务未确认，禁止重发')
                return
            self.check_active(job,links)
            if job['tool']=='plan_route':
                for call in calls:
                    uid=call['agent_id']
                    link=links[uid]
                    agent.trips.get()[uid]=self.options(job,call,link)
                    wire,_=transport(call,link)
                    await agent.preview(link,'plan_route',wire['args']['sites'])
                job['stage']='preview'
                return
            require(not job.get('preview_only'),'未获得执行权限')
            if 'steps' in job:
                await self.run_sequence(job,links,calls)
            else:
                await self.run_batch(job,links,calls)
            self.log('任务结束 · '+job['stage'],'ok' if job['stage']=='complete' else 'warn')
        except asyncio.CancelledError:
            if job.get('adopt') and not job.get('outcomes'):
                await agent.stop_session(links[job['calls'][0]['agent_id']])
            unknown=any(r['state']=='unknown' for r in job.get('outcomes',{}).values())
            job['stage']='unknown' if unknown else 'stopped'
            self.log('已中止调度，请核对每台设备的停止确认','warn')
        except Exception as exc:
            job['stage']='partial' if job.get('steps') else 'failed' if job.get('tasks') else 'rejected'
            job['error']=str(exc) if isinstance(exc,Rejected) else '调度异常 · '+type(exc).__name__
            self.log(job['error'],'warn')
        finally:
            job['ended']=time.time()
            agent.trips.reset(trips)
            agent.observer.reset(observer)
            agent.handoff.reset(transfer)
