"""Finite grammar for the explicitly selected offline demo only."""
import re
from device_io import action_for
from device_id import DEVICE_ID
from layout import ALIASES
from parallel import require, PARALLEL, AIR, GROUND, validate_pair
import skill_dispatch as skills

RETURN_SUFFIX = re.compile(r'(?:再回来|并返回|然后返回|(?:然后|最后|再|并|后)?(?:返航|回基地|返回基地|返回出发点|回车位|回家))[。！!，, ]*$')


def simulate(text, view):
    """Only offline mode uses this explicit, limited grammar."""
    links = view.links
    if skills.INTENT.search(text) or skills.CARGO.search(text):
        parts = [RETURN_SUFFIX.sub('',part) for part in PARALLEL.split(text)]
        selected = skills.offline('同时'.join(parts),links, view.states, view.busy)
        calls = skills.normalize(selected)
        skills.validate_calls(links, calls, text)
        return {'tasks': calls}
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
            action = action_for(links[device][2])
        require((verb!='飞往' or action=='fly') and (verb!='驶往' or action=='drive'),'动作与设备能力冲突')
        ids = [uid for uid,link in links.items() if action_for(link[2])==action]
        require(ids,'未连接该类设备')
        require(len(ids)==1 or device in ids,'有多台同类设备，请指定编号，例如 '+ids[0]+'去医疗站')
        require(action not in commands, '请勿重复派单')
        uid = device if device in ids else ids[0]
        if preview:
            require(len(parts) == 1, '并行任务仅支持一车一机移动')
        commands[action] = dict(agent_id=uid, tool='plan_route' if preview else 'navigate',
                                args={'sites': [ALIASES[g] for g in goals]})
    if len(parts) == 2:
        require(set(commands) == {'drive', 'fly'}, '并行任务必须是一车一机')
        named = text
        for action, call in commands.items():
            named = named.replace(call['agent_id'], '小车' if action == 'drive' else '无人机')
        validate_pair(named, {action: call['args']['sites'] for action, call in commands.items()})
    return {'tasks': list(commands.values())}


def return_requested(job,call,link):
    uid = call["agent_id"]
    text = job['text']
    parts = PARALLEL.split(text)
    if len(parts)==2:
        pattern = AIR if link[2]['can_fly'] else GROUND
        text = next((p for p in parts if uid in p or pattern.search(p)),'')
    home = bool(RETURN_SUFFIX.search(text) and not re.search(r'不要|不用|无需|不必|别|不返|不回',text))
    require(not (home and call['tool']=='recharge'),'请将充电和回家分成两单，可连续提交')
    return home
