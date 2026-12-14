"""Finite grammar for the explicitly selected offline demo only."""
import re
import json
import agent
from device_id import DEVICE_ID
from layout import ALIASES
from parallel import require, PARALLEL
import skill_dispatch as skills

RETURN_SUFFIX = re.compile(r'(?:再回来|并返回|然后返回|(?:然后|最后|再|并|后)?(?:返航|回基地|返回基地|返回出发点|回车位|回家))[。！!，, ]*$')


def mock(text,body,links):
    """Only offline mode uses this explicit, limited grammar."""
    if skills.INTENT.search(text) or skills.CARGO.search(text):
        parts = [RETURN_SUFFIX.sub('',part) for part in PARALLEL.split(text)]
        selected = skills.offline('同时'.join(parts),links,body.states,body.queueable)
        calls = [dict(type='function',function=dict(name=k,arguments=json.dumps(v))) for k,v in selected]
        return agent.parse_decision(dict(choices=[dict(finish_reason='tool_calls',message=dict(tool_calls=calls))]),body)
    commands = {}
    parts = PARALLEL.split(text)
    require(1<=len(parts)<=2,'离线规则仅支持一车一机')
    for part in parts:
        cleaned = re.sub(r'[，。 ,！!、\s]','',part)
        match = re.fullmatch(r'(只?预览)?(?:让|请|派)?(小车|无人机|'+DEVICE_ID+
                             r')(飞往|驶往|前往|去|到)(.+?)(?:的路线|路线)?',
                             RETURN_SUFFIX.sub('',cleaned),re.I)
        require(match,'离线规则未识别指令，请参考下方示例')
        preview,device,verb,goal = match.groups()
        device,goal = device.lower(),goal.upper()
        goals = re.split(r'然后(?:去|到|前往)|再(?:去|到|前往)|接着去|和',goal)
        require(all(g in ALIASES for g in goals),'未知地标或不支持的操作，未派单')
        if device in ('小车','无人机'):
            action = 'drive' if device=='小车' else 'fly'
        else:
            require(device in links,'设备未连接')
            action = agent.action_for(links[device][2])
        require((verb!='飞往' or action=='fly') and (verb!='驶往' or action=='drive'),'动作与设备能力冲突')
        ids = [uid for uid,link in links.items() if agent.action_for(link[2])==action]
        require(ids,'未连接该类设备')
        require(len(ids)==1 or device in ids,'有多台同类设备，请指定编号，例如 '+ids[0]+'去医疗站')
        name = agent.ACTIONS[action] if preview else action
        require(name not in commands,'请勿重复派单')
        args = {'sites':[ALIASES[g] for g in goals]}
        if len(ids)>1:
            args['agent_id'] = device
        commands[name] = args
    if len(parts)==2:
        require(set(commands)=={'drive','fly'},'并行任务必须是一车一机')
        name,args = 'parallel',{}
        for action,params in commands.items():
            args[action] = params['sites']
            if 'agent_id' in params:
                args[action+'_id'] = params['agent_id']
    else:
        name,args = next(iter(commands.items()))
    call = dict(type='function',function=dict(name=name,arguments=json.dumps(args)))
    return agent.parse_decision(dict(choices=[dict(finish_reason='tool_calls',message=dict(tool_calls=[call]))]),body)



def return_requested(job,call,link):
    uid = call["agent_id"]
    text = job['text']
    parts = PARALLEL.split(text)
    if len(parts)==2:
        pattern = agent.AIR if link[2]['can_fly'] else agent.GROUND
        text = next((p for p in parts if uid in p or pattern.search(p)),'')
    home = bool(RETURN_SUFFIX.search(text) and not re.search(r'不要|不用|无需|不必|别|不返|不回',text))
    require(not (home and call['tool']=='recharge'),'请将充电和回家分成两单，可连续提交')
    return home


def simulate(text,view):
    # The legacy finite grammar is only an offline demo input. No model output enters it.
    body=agent.build_request(text,[(l[1],l[2],view.states[k]) for k,l in view.links.items()],
                             queueable=view.busy)
    name,args=mock(text,body,view.links)
    calls=agent.resolve(view.links,name,args,text)
    for c in calls:
        if c['tool'] in ('drive','fly'):
            c['tool']='navigate'
    return {'tasks':calls}
