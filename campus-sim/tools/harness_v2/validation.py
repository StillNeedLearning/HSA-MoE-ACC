"""Simulation admission checks. Only the benchmark grades task meaning."""
from copy import deepcopy
from operations import validate, item_of
from parallel import Rejected, require
from .devices import MAX_STEPS, check_call, transport


def batches(calls):
    """Parallel across devices, ordered within each device."""
    queues={}
    for call in calls:
        queues.setdefault(call['agent_id'],[]).append(call)
    return [[q[n] for q in queues.values() if n<len(q)] for n in range(max(map(len,queues.values())))]


def project(state,uid,tool,args):
    # Static checks only. Before every real step we still read actual stock and energy.
    if tool=='recharge':
        state['sim_battery_pct']=100
    if 'cargo_id' in args:
        item=item_of(state['cargo'],args['cargo_id'])
        if tool=='pickup':
            item.update(site=None,carrier=uid)
        elif tool in ('deliver','unload'):
            item.update(site=args['destination'],carrier=None)

def authorize(decision,view):
    """Validate only the proposed tasks and current world state."""
    require(isinstance(decision,dict),'无效派单')
    if decision=={'refusal':'UNKNOWN'}:
        raise Rejected('模型主动拒绝 UNKNOWN')
    require(set(decision)=={'tasks'} and isinstance(decision['tasks'],list),'非法派单结构')
    calls=decision['tasks']
    require(1<=len(calls)<=len(view.links)*MAX_STEPS,'任务数量超出设备范围')
    counts,freight,states={},{},{}
    for call in calls:
        check_call(call,view.links)
        uid,tool,args=call['agent_id'],call['tool'],call['args']
        counts[uid]=counts.get(uid,0)+1
        require(counts[uid]<=MAX_STEPS,'单机任务步数过多')
        stock=args.get('cargo_id')
        if stock:
            require(freight.setdefault(stock,uid)==uid,'多台设备争用同一货物')
        require(view.available(uid)!='不可用','设备状态无效或已过期')
        if tool=='plan_route':
            require(all(c.get('tool')=='plan_route' for c in calls if isinstance(c,dict))
                    and counts[uid]==1,'预览不能混合执行，每台设备只提交一条路线')
        elif uid not in view.busy:
            try:
                wire,_=transport(call,view.links[uid])
                if uid not in states:
                    states[uid]=deepcopy(view.states[uid])
                validate(view.links[uid][2],states[uid],wire['tool'],wire['args'])
                project(states[uid],uid,tool,args)
            except ValueError as exc:
                raise Rejected(str(exc)) from exc
    return calls
