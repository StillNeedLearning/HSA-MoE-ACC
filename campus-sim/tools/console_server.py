"""Local IF-07 dashboard with per-device assignment queues. No physical backends."""
import argparse
import asyncio
import getpass
import os
import re
import time
from pathlib import Path

import httpx
import uvicorn

import agent
from verified_profile import recommended
from parallel import Rejected, require
import registry
from device_id import DEVICE_ID
from operations import stops

from offline_demo import mock, return_requested
from dispatch_runtime import Runtime, MODES
from web_api import make_app


class Console(Runtime):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.local_profile = recommended()

    async def decide(self,job,links):
        mode = job['mode']
        require(set(links)==set(self.devices(mode)),'设备连接已变化，请重新派单')
        home = re.fullmatch(r'(?:请|让|派)?(小车|无人机|'+DEVICE_ID+r')(?:回家|返航|回基地|返回基地|回车位|返回车位|前往基地)',
                            re.sub(r'[，。 ,！!\s]','',job['text']),re.I)
        if home:
            who = home[1].lower()
            ids = [u for u,(_,_,p) in links.items() if who in (u,'无人机' if p['can_fly'] else '小车')]
            require(len(ids)==1,'请指定一台设备返回基地')
            action = agent.action_for(links[ids[0]][2])
            job.update(tool=action,calls=[dict(agent_id=ids[0],tool=action,args={'sites':['BASE']})])
            return job['calls']
        # Do not poll somebody else's running MCP task to renew its heartbeat.
        occupied = {uid for uid in links if self.owner(mode,uid)}
        async def read(uid,link):
            if uid in occupied and uid in self.idle[mode]:
                return self.idle[mode][uid]
            state = await agent.state_of(link[0],link[2])
            if mode=='dry-run':
                state['position_m'] = self.parked.get(uid,link[2].get('home_m',[0,0,0]))
            elif self.monitor:
                live = self.monitor.sample(uid)
                state['position_m'] = live['position'] if live else None
            return state
        states = await asyncio.gather(*(read(uid,link) for uid,link in links.items()))
        body = agent.build_request(job['text'],[(t,p,s) for (_,t,p),s in zip(links.values(),states)],
                                   queueable=occupied)
        if job['engine']=='mock':
            name,sites = mock(job['text'],body,links)
        elif job['engine']=='lfm3':
            self.log('本地 LFM3 正在决策 · '+job['text'])
            async with httpx.AsyncClient(timeout=httpx.Timeout(150.,connect=3.),trust_env=False,
                                         follow_redirects=False) as client:
                name,sites = await agent.decide(client,None,body,metrics=job['metrics'],local=True,
                                               profile=self.local_profile,
                                               trace=job.setdefault('modelOutput',{}))
        else:
            async with httpx.AsyncClient(timeout=25.,follow_redirects=False) as client:
                name,sites = await agent.decide(client,self.key,body,metrics=job['metrics'])
        job.update(tool=name,sites=sites)
        require(name!='UNKNOWN','模型拒绝了该任务，请检查目标与设备能力')
        calls = job['calls'] = agent.resolve(links,name,sites,job['text'])
        self.log('工具决策 · '+agent.compact(calls))
        return calls

    def options(self,job,call,link):
        uid = call['agent_id']
        if job['mode']=='sitl':
            live = self.monitor.sample(uid) if self.monitor else None
            require(live,'Gazebo 设备未在线，未派单')
            origin = live['position']
        else:
            origin = self.parked.get(uid,link[2].get('home_m',[0,0,0]))
        home = return_requested(job,call,link)
        return dict(origin=origin[:2],home=home)

    async def transfer(self,job,link,state):
        # One independently queued flight may take over from another. Group
        # assignments keep their original all-or-nothing cancellation boundary.
        uid = state['agent_id']
        if job.get('stopping') or job.get('recall') or job.get('tool')=='parallel':
            return False
        successor = next((j for j in self.active.values() if j is not job and uid in j.get('resources',[])),None)
        if (not successor or successor['stage']!='queued' or successor.get('stopping')
                or successor.get('tool') not in ('fly','navigate','inspect','recharge')
                or self.links[job['mode']].get(uid) is not link):
            return False
        call = successor['calls'][0]
        options = self.options(successor,call,link)
        options.update(via=state['target'],previous=state['task_id'])
        token = agent.trips.set({uid:options})
        observer = agent.observer.set(lambda *args:self.observe(successor,*args))
        try:
            await agent.prepare(link,call,successor['text'])
            if successor.get('stopping') or self.stopping or successor['id'] not in self.active:
                return False
            ack = await agent.start_task(link,call['tool'],stops(call['tool'],call['args']),call['args'])
            if successor.get('stopping') or successor['id'] not in self.active:
                await agent.stop_session(link)
                return False
            successor.update(adopt=ack,departure=options)
            job['handoffTo'] = successor['id']
            self.log(uid+' · 已到站，空中接续下一单','ok')
            return True
        except Rejected:
            # If the new task does not pass preflight the first one can still park.
            return False
        finally:
            agent.observer.reset(observer)
            agent.trips.reset(token)

    async def run(self,job):
        token = agent.observer.set(lambda *args:self.observe(job,*args))
        policy = agent.trips.set({})
        transfer = agent.handoff.set(lambda link,state:self.transfer(job,link,state))
        mode = job['mode']
        links = dict(self.links[mode])
        selected = []
        try:
            # Resolve in submission order. Wait only for earlier jobs claiming
            # the same devices or cargo, never while holding the decision lock.
            async with self.decisions:
                calls = await self.decide(job,links)
                targets = [c['agent_id'] for c in calls if c['tool']!='plan_route']
                resources = set(targets)
                resources.update('cargo:'+c['args']['cargo_id'] for c in calls if 'cargo_id' in c['args'])
                blockers = [self.runners[uid] for uid,other in self.active.items()
                            if resources.intersection(other.get('resources',()))]
                job['resources'] = sorted(resources)
            if blockers:
                job['stage']='queued'
                self.log('等待设备 · '+job['text'])
                # Waiting does not propagate cancellation to the preceding job.
                await asyncio.wait(blockers)
            require(not self.stopping and not job.get('stopping'),'任务已中止')
            require(all(self.links[mode].get(c['agent_id']) is links[c['agent_id']] for c in calls),
                    '设备连接已变化，请重新派单')
            if targets and mode=='sitl':
                require(self.monitor and all(self.monitor.sample(d) for d in targets),'Gazebo 设备未在线，未派单')
            selected = targets
            job.update(assigned=selected,stage='planning',started=time.time())
            for c in calls:
                uid = c['agent_id']
                agent.trips.get()[uid] = job.get('departure') or self.options(job,c,links[uid])
            if job.get('adopt'):
                call = calls[0]
                job['result'] = await agent.start_and_monitor(links[call['agent_id']],call['tool'],
                    stops(call['tool'],call['args']),call['args'],adopt=job['adopt'])
            else:
                job['result'] = await agent.dispatch(links,calls,job['text'])
            job['stage'] = 'complete' if selected else 'preview'
            self.log('任务完成' if selected else '已生成路线预览，设备未移动','ok')
        except asyncio.CancelledError:
            if selected and job.get('tool')!='parallel':
                await asyncio.gather(*(agent.stop_session(links[d]) for d in selected))
            job['stage']='stopped'
            self.log('已中止任务，请核对设备状态','warn')
        except Exception as exc:
            while isinstance(exc,BaseExceptionGroup):
                exc=exc.exceptions[0]
            final = next(iter(job['states'].values()),{})
            if (job.get('recall') and final.get('phase')=='returned' and final['done']
                    and not final['requires_intervention'] and final['visited'][-1:]==['BASE']
                    and (final.get('stopped') or (final.get('armed') is False and final.get('in_air') is False))):
                job['stage']='returned'
                self.log('提前返回基地，未执行的任务已取消','ok')
            elif job.get('stopping'):
                job['stage']='stopped'
                self.log('任务已取消','warn')
            else:
                job['stage']='rejected' if not job['tasks'] else 'failed'
                job['error']=str(exc) if isinstance(exc,Rejected) else '执行异常，请核对连接和设备状态'
                self.log(job['error'],'warn')
            if job['tasks'] and job.get('tool')!='parallel':
                for d in selected:
                    if not job['states'].get(d,{}).get('done'):
                        await agent.stop_session(links[d])
        finally:
            job['ended']=time.time()
            agent.observer.reset(token)
            agent.trips.reset(policy)
            agent.handoff.reset(transfer)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port',type=int,default=8780)
    p.add_argument('--ask-key',action='store_true')
    p.add_argument('--devices',type=Path,default=registry.DEFAULT)
    options=p.parse_args()
    secret=os.environ.pop('DEEPSEEK_API_KEY','').strip()
    if options.ask_key:
        secret=getpass.getpass('DeepSeek API key (hidden): ').strip()
    uvicorn.run(make_app(options.port,Console(secret,options.devices)),host='127.0.0.1',port=options.port,
                access_log=False,proxy_headers=False,timeout_graceful_shutdown=45)
