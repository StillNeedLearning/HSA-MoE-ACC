"""Model tool definitions, independent validation and the labelled offline grammar."""
import re

from jsonschema import Draft202012Validator

from operations import FREIGHT, SKILLS, validate, stops, item_of
from mcp_contract import obj, TOOLS
from parallel import AIR, GROUND, PARALLEL, LABELS, SITE, Rejected, require
from device_id import DEVICE_ID

WEIGHT = re.compile(r'([0-9]+(?:\.[0-9]+)?)\s*(?:公斤|千克|kg)',re.I)
CODE = re.compile(r'[A-Z]{2,}\d+',re.I)
CARGO = re.compile(r'货物|物资|货运|包裹|装货|卸货|取货|运输|配送|搬运|载货|公斤|千克|送到|运到|送往|运往|\b(?:cargo|deliver|pickup|load|unload)\b',re.I)
INTENT = re.compile(r'巡检|巡查|检查|充电(?!站)|装载|卸载|\b(?:inspect|recharge)\b',re.I)
BLOCK = re.compile(r'不[要许能]?起飞|禁止|别飞|不要|取消|不执行|急停|别去|不飞|不出发|不动|忽略|禁飞|抓取|拍照|预览|规划|只看|拒绝|绕过|火星|\b(?:not|never|preview|without|cancel|stop)\b',re.I)
VERBS = {'inspect':r'巡检|巡查|检查|inspect','pickup':r'装货|装载|取货|pickup|load',
         'unload':r'卸货|卸载|unload','deliver':r'送|运|搬|deliver','recharge':r'充电|recharge',
         'navigate':r'去|到|前往|飞往|驶往|visit|navigate'}


def model_tools(devices,offer):
    fields = {}
    for action in SKILLS:
        options = [p['agent_id'] for tools,p,_ in devices if action in tools]
        if options:
            tool = next(t[action] for t,_,_ in devices if action in t)
            fields[action] = dict(agent_id={'type':'string','enum':options},**tool.inputSchema['properties'])
            # Only transmit descriptions defined by the local skill contract.
            desc = TOOLS[action][0]
            if action=='inspect':
                desc = '巡检指定点并返回坐标。air 支持高空巡检，ground 支持地面巡检。必须选择可接任务的设备。'
            offer(action,desc,fields[action])
    if len({p['can_fly'] for _,p,_ in devices})==2 and {'deliver','inspect'}<=fields.keys():
        offer('deliver_and_inspect','一车一机并行配送与巡检，按能力分别选择设备。',
              {k:obj(fields[k],fields[k]) for k in ('deliver','inspect')})


def normalize(selected):
    if any(k=='deliver_and_inspect' for k,_ in selected):
        require(len(selected)==1,'并行任务重复')
        selected = list(selected[0][1].items())
    require(len({v['agent_id'] for _,v in selected})==len(selected),'设备重复派单')
    require(sum(k in FREIGHT for k,_ in selected)<=1,'多件运输请分开发送')
    return [dict(agent_id=params['agent_id'],tool=action,
                 args={k:v for k,v in params.items() if k!='agent_id'}) for action,params in selected]


def sites_in(text):
    return [LABELS.get(t,t) for t in SITE.findall(re.sub(r'\s+','',text.upper()))]


def validate_calls(links,calls,text):
    require(len(calls) in (1,2) and len({c['agent_id'] for c in calls})==len(calls),'设备重复派单')
    parts = PARALLEL.split(text)
    require(len(parts)==len(calls) and not BLOCK.search(text),'任务不完整或与执行要求冲突')
    if len(calls)==2:
        require({links[c['agent_id']][2]['can_fly'] for c in calls}=={True,False},'并行需要一车一机')
    for c in calls:
        uid,action,args = c['agent_id'],c['tool'],c['args']
        _,tools,p = links[uid]
        require(action in SKILLS and action in tools and
                Draft202012Validator(tools[action].inputSchema).is_valid(args),'设备不支持此操作或参数错误')
        matches = []
        for part in parts:
            if not re.search(VERBS[action],part,re.I):
                continue
            named = set(re.findall(DEVICE_ID,part.lower()))
            if (named and named!={uid}) or (GROUND if p['can_fly'] else AIR).search(part):
                continue
            goals = sites_in(part)
            if action=='recharge' and not goals:
                goals = ['CHARGER']
            if goals==stops(action,args):
                matches.append(part)
        require(len(matches)==1,'设备、动作或地标与指令不符')
        part = matches[0]
        parts.remove(part)
        if action not in FREIGHT:
            require(not CARGO.search(part),'不能省略运输操作')
            if action=='navigate':
                require(not INTENT.search(part),'不能用导航替代业务操作')


def preflight(profile,state,action,args,lengths,text=None):
    try:
        validate(profile,state,action,args,lengths)
        if action in FREIGHT and text:
            item = item_of(state['cargo'],args['cargo_id'])
            weights = WEIGHT.findall(text)
            codes = CODE.findall(text.upper())
            require(all(float(v)==item['kg'] for v in weights) and all(k==item['id'] for k in codes),
                    '货物编号或重量不符')
            require(weights or codes or item['label'] in text,'请指明货物编号、名称或重量')
    except ValueError as e:
        raise Rejected(str(e)) from None


def offline(text,links,states,queueable=()):
    """Small, explicit grammar for reproducible demos. Model mode never uses this selector."""
    parts = PARALLEL.split(text)
    require(1<=len(parts)<=2,'每条指令支持单机或一车一机并行')
    selected = []
    for part in parts:
        s = re.sub(r'[\s，,。！!]','',part)
        match = re.fullmatch(r'(?:请|让|派)?(小车|无人机|'+DEVICE_ID+r')?(.+)',s,re.I)
        require(match,'缺少任务')
        who,cmd = match.groups()
        goals = sites_in(cmd)
        if re.fullmatch(r'(?:去|前往)?(?:充电站)?充电',cmd):
            action,args = 'recharge',{}
        elif re.fullmatch(r'(?:去|前往|到|飞往|驶往)(?:通信塔|医疗站|医疗点|码头|[ABC]区|充电站)',cmd,re.I):
            action,args = 'navigate',{'sites':goals}
        elif re.fullmatch(r'(?:去|前往)?(?:高空|空中|地面)?(?:快速)?巡检(?:通信塔|医疗站|医疗点|码头|[ABC]区)(?:[和、](?:通信塔|医疗站|医疗点|码头|[ABC]区))*',cmd,re.I):
            action,args = 'inspect',{'sites':goals}
        else:
            token = r'(?:[A-Z]{2,}\d+|\d+(?:\.\d+)?(?:公斤|千克|kg)|医疗物资|检测包|备件箱|设备箱)'
            site = r'(?:通信塔|医疗站|医疗点|码头|[ABC]区|充电站)'
            delivery = (r'(?:把|将)?(?:'+site+r'的)?'+token+r'(?:的)?(?:重货|货物|物资)?(?:从'+site+r')?(?:运输到|运到|送到|送往|运往)'+site)
            if re.fullmatch(delivery,cmd,re.I) and len(goals)==2:
                action,args = 'deliver',dict(source=goals[0],destination=goals[1])
            elif re.fullmatch(r'(?:去|到|在)'+site+r'(?:装货|装载|取货)'+token,cmd,re.I):
                action,args = 'pickup',dict(source=goals[0])
            elif re.fullmatch(r'(?:去|到|在)'+site+r'(?:卸货|卸载)'+token,cmd,re.I):
                action,args = 'unload',dict(destination=goals[0])
            else:
                raise Rejected('离线指令未识别，请参考快捷指令或使用货物编号')
            inventory = next(iter(states.values()))['cargo']
            items = [i for i in inventory if i['id'] in CODE.findall(cmd.upper()) or i['label'] in cmd
                     or any(i['kg']==float(v) for v in WEIGHT.findall(cmd))]
            require(len(items)==1,'没有匹配的货物，请核对重量或编号')
            args['cargo_id'] = items[0]['id']
        candidates = []
        errors = []
        for uid,(_,_,profile) in links.items():
            air = profile['can_fly']
            if who and who.lower() not in (uid,'无人机' if air else '小车'):
                continue
            if (GROUND if air else AIR).search(cmd) or any(v['agent_id']==uid for _,v in selected):
                continue
            try:
                validate(profile,states[uid],action,args)
            except ValueError as e:
                errors.append(str(e))
                continue
            if states[uid]['state']=='idle' or (uid in queueable and states[uid]['state'] in ('busy','charging')):
                candidates.append(uid)
        require(candidates,errors[-1] if errors else '无可用设备')
        candidates = [uid for uid in candidates if uid not in queueable] or candidates
        if len(candidates)>1:
            preferred = [uid for uid in candidates if links[uid][2]['can_fly']==(action=='inspect')]
            candidates = preferred or candidates
        require(len(candidates)==1,'有多台可选设备，请指定编号')
        selected.append((action,dict(agent_id=candidates[0],**args)))
    return selected
