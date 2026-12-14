"""Monitor a single simulated device without allowing its failure to cancel sibling work."""
import asyncio
import time

import device_io as agent
from operations import stops
from parallel import Rejected, require


async def confirm_stop(hub, job, uid, link):
    """Permit reuse only when the same session positively confirms a terminal state."""
    report = job['outcomes'][uid]
    report['stop_requested'] = time.time()
    try:
        async with asyncio.timeout(40):
            ack = await link[0].call_tool('emergency_stop',{})
            if not ack.isError:
                report['stop_ack_at']=time.time()
            while True:
                state = await agent.state_of(link[0],link[2])
                require(hub.links[job['mode']].get(uid) is link,'停止期间设备会话变化')
                report['last_seen']={'task_id':state['task_id'],'phase':state['phase'],'at':time.time()}
                require(state['task_id'] and job['tasks'].get(uid)==state['task_id'],'无法匹配原任务')
                hub.observe(job,'state',uid,state)
                if state['done']:
                    stopped = state.get('stopped') or (state.get('armed') is False and state.get('in_air') is False)
                    if stopped and not state['requires_intervention']:
                        report.update(stopped=True,confirmed_at=time.time())
                        return True
                    break
                await asyncio.sleep(.08)
    except asyncio.CancelledError:
        # A second stop can interrupt the first acknowledgement. Its outcome is unconfirmed.
        report.update(state='unknown',stopped=None)
        hub.quarantine.add((job['mode'],uid))
        raise
    except Exception:
        pass
    report.update(state='unknown',stopped=None)
    hub.quarantine.add((job['mode'],uid))
    return False


async def execute(hub,job,link,call):
    uid,tool,args = call['agent_id'],call['tool'],call['args']
    result = job['outcomes'][uid]
    result.update(state='submitting',submitted_at=time.time())
    try:
        receipt=await agent.start_and_monitor(link,tool,stops(tool,args),args,adopt=job.get('adopt'))
        require(receipt['agent_id']==uid and job['tasks'][uid]==receipt['task_id'],'回执编号不符')
        result.update(state='complete',receipt=receipt)
    except asyncio.CancelledError:
        result['state']='stopping'
        if await confirm_stop(hub,job,uid,link):
            result['state']='stopped'
        raise
    except Exception as exc:
        reason=str(exc) if isinstance(exc,Rejected) else '设备通信或回执异常'
        result.update(state='failed',reason=reason)
        if job.get('recall') and job['states'].get(uid,{}).get('phase')=='returned':
            state=job['states'][uid]
            if (state['done'] and not state['requires_intervention'] and state['visited'][-1:]==['BASE']
                    and (state.get('stopped') or (state.get('armed') is False and state.get('in_air') is False))):
                result.update(state='returned',reason='已确认提前返回')
                return
        if await confirm_stop(hub,job,uid,link) and job.get('stopping'):
            result['state']='stopped'
    finally:
        result['ended']=time.time()


async def execute_all(hub,job,links,calls):
    job['outcomes']={c['agent_id']:{'state':'pending'} for c in calls}
    # Device exceptions become individual results. Cancelling the parent still stops every child.
    async with asyncio.TaskGroup() as group:
        for c in calls:
            uid=c['agent_id']
            task=group.create_task(execute(hub,job,links[uid],c))
            hub.motion[job['mode'],uid]=job,task
    records=job['outcomes']
    receipts={uid:r['receipt'] for uid,r in records.items() if r['state']=='complete'}
    job['result']={'receipts':receipts}
    states={r['state'] for r in records.values()}
    if states=={'complete'}:
        job['stage']='complete'
    elif states=={'returned'}:
        job['stage']='returned'
    else:
        job['stage']=('unknown' if 'unknown' in states else 'partial' if receipts else
                      'stopped' if job.get('stopping') or states=={'stopped'} else 'failed')
        job['error']=' / '.join(uid+' '+r.get('reason',r['state']) for uid,r in records.items()
                                 if uid not in receipts)
    if job['mode']=='sitl' and len(receipts)==2:
        pair={agent.action_for(links[k][2]):v for k,v in receipts.items()}
        try:
            job['result'].update(agent.measure(agent.ROOT/'.runtime/logs',pair))
        except (OSError,ValueError,KeyError,Rejected):
            job['result']['moving_overlap_s']=None
