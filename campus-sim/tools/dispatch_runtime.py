"""Simulation job lifecycle. No web server or inference dependency."""
import asyncio
import math
import re
import time
from uuid import uuid4
import device_io as agent
import registry
from layout import NAMES
from operations import World
from parallel import Rejected, require

MODES = registry.MODES

PHASES = dict(handoff='到站交接',charging='模拟充电中',queued='排队中',connecting='连接中',ready='准备就绪',takeoff='起飞中',flying='飞行中',
              driving='行驶中',returning='返回中',arrived='已到站',landing='降落中',completed='任务完成',
              stopping='停止中',stopped='已停止',cancelled='已取消',failed='失败',holding='悬停待处理',
              timed_out='已超时',low_battery='低电量返航',paused='已暂停',returned='已返航')


class Runtime:
    supports_preview=False
    allow_partial = False

    def __init__(self,key='',path=registry.DEFAULT):
        self.key = key
        self.links = {b:{} for b in MODES}
        self.idle = {b:{} for b in MODES}
        self.cargo = {b:[] for b in MODES}
        self.parked = World('dry-run').read().get('parked',{})
        self.jobs,self.logs = [],[]
        self.task = self.current = self.monitor = None
        self.active, self.runners = {}, {}
        self.decisions = asyncio.Lock()
        self.stopping = self.closing = False
        self.path = path
        self.modes = MODES
        self.workers,self.roster = {},{}
        self.watcher = self.loaded = None
        self.reloading = self.invalid = False

    def log(self,message,kind='info'):
        self.logs.insert(0,dict(time=time.time(),message=message,kind=kind))
        del self.logs[100:]

    def devices(self,mode):
        return [uid for uid,entry in self.roster.items() if mode in entry.modes]

    async def reload(self):
        if self.busy or self.reloading:
            return
        try:
            stat = self.path.stat()
            stamp = (stat.st_ino,stat.st_mtime_ns,stat.st_size)
            if stamp==self.loaded and not self.invalid:
                return
            roster = registry.load(self.path,validate_launchers=not self.allow_partial)
        except (OSError,Rejected,ValueError,TypeError):
            if not self.invalid:
                self.log('设备清单无效，保留原连接，暂停接收新任务','warn')
            self.invalid = True
            return
        self.reloading = True
        try:
            wanted = {(mode,uid):entry for uid,entry in roster.items() for mode in entry.modes if mode in self.modes}
            removed = []
            for key,worker in list(self.workers.items()):
                mode,uid = key
                if wanted.get(key)!=self.roster[uid] or worker.done():
                    self.workers.pop(key)
                    worker.cancel()
                    removed.append(worker)
                    self.idle[mode].pop(uid,None)
                    self.log(f'{uid} 已移除 · {mode}')
            await asyncio.gather(*removed,return_exceptions=True)
            self.roster = roster
            for key,entry in wanted.items():
                if key not in self.workers:
                    self.workers[key] = asyncio.create_task(self.maintain(key[0],entry))
            self.loaded,self.invalid = stamp,False
            self.log(f'已加载设备清单 · {len(roster)} 台','ok')
        finally:
            self.reloading = False

    async def watch(self):
        while True:
            await asyncio.sleep(.6)
            await self.reload()

    async def maintain(self,mode,entry):
        device = entry.id
        offline = False
        while not self.closing:
            try:
                async with registry.connect_device(entry,mode) as link:
                    while True:
                        # The dispatch coroutine alone renews an active task's heartbeat.
                        if not self.owner(mode,device):
                            async with asyncio.timeout(2 if self.allow_partial else None):
                                data = await agent.state_of(link[0],link[2])
                            if not self.owner(mode,device):
                                self.idle[mode][device] = data
                                self.cargo[mode] = data['cargo']
                        if device not in self.links[mode]:
                            self.links[mode][device] = link
                            self.log(f"{device} MCP 已连接 · {mode}",'ok')
                            offline = False
                        await asyncio.sleep(1.5)
            except asyncio.CancelledError:
                raise
            except Exception:
                if not offline:
                    self.log(f"{device} MCP 连接中断 · {mode}",'warn')
                    offline = True
            finally:
                self.links[mode].pop(device,None)
            await asyncio.sleep(2)

    @property
    def busy(self):
        return bool(self.active)

    def owner(self,mode,device):
        return next((j for j in self.active.values() if j['mode']==mode
                     and device in j.get('assigned',())),None)

    def finished(self,job):
        # Also handles a task cancelled before its coroutine ever started.
        self.runners.pop(job['id'])
        self.active.pop(job['id'])
        if 'ended' not in job:
            job.update(stage='stopped',ended=time.time())
        if not self.busy:
            self.stopping = False
        self.jobs[:] = [j for i,j in enumerate(self.jobs) if i<30 or j['id'] in self.active]

    async def start(self,modes=MODES):
        self.modes = modes
        self.log('调度服务已启动')
        try:
            if 'sitl' in modes:
                from console_gz import Monitor
                self.monitor = Monitor()
        except Exception:
            self.log('Gazebo 遥测不可用，可使用离线演练','warn')
        await self.reload()
        self.watcher = asyncio.create_task(self.watch())

    async def close(self):
        self.closing = True
        if self.watcher:
            self.watcher.cancel()
            await asyncio.gather(self.watcher,return_exceptions=True)
        if self.busy:
            await self.stop(next(iter(self.active)),True)
            await asyncio.gather(*self.runners.values(),return_exceptions=True)
        for worker in self.workers.values():
            worker.cancel()
        await asyncio.gather(*self.workers.values(),return_exceptions=True)

    def observe(self,job,event,device,value):
        if event=='plan':
            job['plans'][device] = value
        elif event=='accepted':
            job['tasks'][device] = value
            job['stage']='running'
            self.log(f'{device} 已接单 · {value[:8]}','ok')
        elif event=='state':
            previous = job['states'].get(device,{})
            for event in value['events'][len(previous.get('events',[])):]:
                label = dict(pickup='已装货',unload='已卸货',inspect='巡检到点',recharge='模拟电量已充满')[event['event']]
                message = f"{device} · {NAMES[event['site']]} {label} {event['cargo_id'] or ''}"
                job.setdefault('receipts',[]).append(dict(message=message,**event))
                self.log(message,'ok')
            phase = value['phase']
            if (previous.get('phase'),previous.get('target')) != (phase,value['target']):
                self.log(f"{device} · {PHASES.get(phase,phase)} {NAMES.get(value['target'],'')}")
            job['states'][device] = self.idle[job['mode']][device] = value
            self.cargo[job['mode']] = value['cargo']
            pos = value.get('position_m')
            if pos:
                if job['mode']=='dry-run' and value['done'] and (value.get('stopped') or value.get('armed') is False):
                    self.parked[device] = pos
                    with World('dry-run').edit() as data:
                        data.setdefault('parked',{})[device] = pos
                trace = job['tracks'].setdefault(device,[])
                if not trace or math.dist(trace[-1],pos)>.045:
                    trace.append(pos)
                    if len(trace)>500:
                        trace[:] = trace[::2]

    def direct_control(self,text):
        return False

    def submit(self,text,mode,engine,*,preview_only=False):
        require(type(preview_only) is bool,'预览权限必须是布尔值')
        require(not preview_only or self.supports_preview,'此版本不支持只读预览')
        require(not self.stopping and not self.closing,'正在停止，请稍后重试')
        require(not self.busy or self.current['mode']==mode,'请先完成当前仿真模式的任务')
        require(mode in MODES and engine in ('mock','deepseek','lfm3'),'不支持的执行方式')
        require(engine!='deepseek' or self.key or self.direct_control(text),'请先在设置中配置 DeepSeek')
        require(isinstance(text,str) and 0<len(text.strip())<=400 and not re.search(r'sk-[\w-]{8,}',text),
                '指令为空、过长或含有疑似密钥')
        require(not self.invalid and not self.reloading,'设备清单无效或正在更新')
        require(self.links[mode],'暂无已连接的设备')
        require(self.allow_partial or self.links[mode].keys()==set(self.devices(mode)),'MCP 尚未全部连接')
        job = dict(id=uuid4().hex,text=text.strip(),mode=mode,engine=engine,created=time.time(),preview_only=preview_only,
                   stage='thinking',plans={},tasks={},states={},tracks={},metrics={},error=None)
        self.current = job
        self.jobs.insert(0,job)
        self.log('收到任务 · '+text.strip())
        self.active[job['id']] = job
        self.task = self.runners[job['id']] = asyncio.create_task(self.run(job))
        self.task.add_done_callback(lambda _:self.finished(job))
        return job['id']

    async def recall(self,job_id):
        job = self.active.get(job_id) if isinstance(job_id,str) else None
        require(job and not job.get('stopping') and not job.get('recall')
                and job.get('tool')!='parallel' and len(job['tasks'])==1,'当前任务无法提前返回')
        uid,task = next(iter(job['tasks'].items()))
        state = job['states'].get(uid,{})
        require(state.get('phase') in ('flying','driving','charging'),'设备当前无法提前返回')
        require(state['phase']!='charging' or state.get('armed') is not False,'无人机已落地充电，请另发回家指令')
        job['recall'] = True
        result = await self.links[job['mode']][uid][0].call_tool('return_home',{'task_id':task})
        require(not result.isError and result.structuredContent['task_id']==task,'返程请求未确认')
        self.log(uid+' · 已请求提前返回')

    def emergency_stop(self):
        self.log('触发全局急停，清空等待队列','warn')
        self.stopping = bool(self.active)
        requested = time.time()
        for uid,other in self.active.items():
            if not other.get('emergency'):
                other.update(emergency=True,stopping=True,stop_requested_at=requested)
                self.runners[uid].cancel()

    async def stop(self,job_id,emergency):
        require(isinstance(job_id,str) and job_id in self.active,'任务已结束或编号已过期')
        job = self.active[job_id]
        if emergency:
            self.emergency_stop()
            return
        if job.get('stopping'):
            return
        job['stopping']=True
        self.log('请求取消 · '+job['text'],'warn')
        if not job['tasks'] or len(job['tasks'])<len(job.get('calls',())):
            self.runners[job_id].cancel()
            return
        calls = [self.links[job['mode']][d][0].call_tool('abort',{'task_id':uid})
                 for d,uid in job['tasks'].items() if not job['states'].get(d,{}).get('done')]
        results = await asyncio.gather(*calls,return_exceptions=True)
        if any(isinstance(r,Exception) or r.isError for r in results):
            self.log('取消未确认，已请求停止','warn')
            if job_id in self.runners and not job.get('emergency'):
                self.runners[job_id].cancel()

    def snapshot(self,mode):
        require(mode in MODES,'未知仿真后端')
        job=self.current if self.current and self.current['mode']==mode else None
        active_jobs = [j for j in self.active.values() if j['mode']==mode]
        devices={}
        cargo = self.cargo[mode]
        for d in self.devices(mode):
            link=self.links[mode].get(d)
            raw=self.idle[mode].get(d,{})
            service = raw
            owner = self.owner(mode,d)
            try:
                live=self.monitor.sample(d) if self.monitor and mode=='sitl' else None
            except Exception:
                # A broken telemetry stream must not take down the entire state endpoint.
                live=None
            if mode=='dry-run' and not raw.get('live') and not (owner or (job and d in job['states'])):
                raw={}
            active=bool(owner and d in owner['tasks'] and not raw.get('done'))
            pos=raw.get('position_m') if mode=='dry-run' else None
            if mode=='dry-run' and not pos:
                pos=self.parked.get(d,link[2].get('home_m',[0,0,0])) if link else None
            devices[d]=dict(connected=bool(link),online=bool(link and (mode=='dry-run' or live)),
                tools=list(link[1]) if link else [],profile=link[2] if link else {},
                phase=raw.get('phase') if active else ('busy' if raw.get('live') and not raw.get('done') else 'idle'),
                position=live['position'] if live else pos,
                speed=live['speed'] if live else (raw.get('sensors',{}).get('speed_m_s') if active else None),
                channels=live['channels'] if live else None,
                battery=raw.get('battery_pct') if mode=='sitl' and active and raw.get('live') else None,
                simulatedBattery=service.get('sim_battery_pct'),payload=service.get('payload_kg'),
                target=raw.get('target') if active else None,alert=bool(raw.get('requires_intervention')))
        history=[{k:v for k,v in j.items() if k not in ('tracks','plans','states','result')} for j in self.jobs]
        return dict(devices=devices,cargo=cargo,mode=mode,job=job,activeJobs=active_jobs,history=history,logs=self.logs,
                    registryReady=bool(not self.invalid and not self.reloading and devices
                                       and all(d['connected'] for d in devices.values())),
                    keyConfigured=bool(self.key),busy=self.busy,stopping=self.stopping,
                    activeMode=self.current['mode'] if self.busy else None,
                    activeId=next(iter(self.active),None))
