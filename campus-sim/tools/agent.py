"""Model tool decisions followed by locally supervised MCP calls."""
import argparse
import asyncio
import getpass
import json
import os
from pathlib import Path
from uuid import uuid4
import re
import sys
import time

import httpx
from jsonschema import Draft202012Validator
import mcp_contract
import registry
import skill_dispatch as skills
from operations import SKILLS, stops, task_energy_available, fits_payload
from registry import state_of

from parallel import AIR, GROUND, PARALLEL, Rejected, measure, require, route_gap, validate_pair

from model_config import ENDPOINT, MODEL, LOCAL_MODEL, LOCAL_URL
from device_io import (observer, trips, handoff, itinerary, notify, compact, action_for, no_duplicates,
                       preview, ready, start_task, start_and_monitor, stop_session)

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = {'fly':'plan_route','drive':'plan_drive'}

CASES = [
    ('只预览一下从基地到医疗站的路线，不要起飞。', 'plan_route', ['MEDBAY']),
    ('飞到火星基地看看，然后回来。', 'UNKNOWN', []),
    ('先去 A 区上空停一下，再去通信塔，最后返回基地。', 'fly', ['ZONE_A', 'TOWER']),
]


def request_body(command, tools, profile, state, ground=None):
    return build_request(command,[(tools,profile,state)] + ([ground] if ground else []))


ID_TOKEN = re.compile(r'(?<![a-z0-9-])[a-z][a-z0-9]*-[0-9]+(?![a-z0-9-])', re.I)


def mentioned(text):
    return set(ID_TOKEN.findall(text.lower()))


class ModelRequest(dict):
    # Local validation context stays outside the JSON body sent to the API.
    def __init__(self,body,groups):
        super().__init__(body)
        self.roles = {uid:action for action,ids in groups.items() for uid in ids}

    def guard_text(self):
        def label(match):
            return '无人机' if self.roles[match.group().lower()]=='fly' else '小车'
        return ID_TOKEN.sub(label,self['messages'][-1]['content'])


def build_request(command, devices, *, queueable=()):
    require(0 < len(command.strip()) <= 400 and not re.search(r'sk-[\w-]{12,}', command),
            '指令为空、过长或含有疑似密钥')
    require(devices and mentioned(command)<={p['agent_id'] for _,p,_ in devices},'设备不存在或未连接')
    functions,summary,groups = [],[],{}
    for tools,profile,state in devices:
        action = action_for(profile)
        groups.setdefault(action,[]).append(profile['agent_id'])
        entry = {k:profile[k] for k in ('agent_id','kind','can_fly','can_grasp','can_carry',
                                        'max_payload_kg','max_setpoint_speed_m_s','sites','roads_only') if k in profile}
        entry.update(state=state['state'],tool=action,preview=ACTIONS[action])
        if 'sim_battery_pct' in state:
            allowed = '可接任务' if task_energy_available(profile,state) else '低电量，仅可申请充电'
            if profile['agent_id'] in queueable and not state.get('requires_intervention') and state['state']!='error':
                allowed = '忙碌，可排队，执行前重新校验'
            elif state['state']!='idle' or state.get('requires_intervention') or not state.get('done'):
                allowed = '不可派单'
            entry.update(availability=allowed,inspection_sites=profile['inspection_sites'],
                         loadable_ids=[c['id'] for c in state['cargo']
                                       if not state['payload_kg'] and c['site'] and not c['carrier']
                                       and fits_payload(profile,c['kg'])])
            entry.update(sim_battery_pct=state['sim_battery_pct'],payload_kg=state['payload_kg'],
                         exclusive_limit=profile['payload_limit_exclusive'],reserve_pct=profile['reserve_pct'],
                         inspection=profile['inspection_mode'],min_launch_pct=profile.get('min_launch_battery_pct'))
        if profile.get('home_m'):
            entry['home_m'] = profile['home_m']
        if state.get('position_m') is not None:
            entry['position_m'] = state['position_m']
        if state['live']:
            entry['battery_pct'] = state['battery_pct']
        summary.append(entry)

    def offer(name,desc,properties):
        functions.append({'type':'function','function':dict(name=name,description=desc,
                            parameters=mcp_contract.obj(properties,properties.keys()))})

    pair = {}
    for action,ids in groups.items():
        tools,profile,_ = next(d for d in devices if d[1]['agent_id']==ids[0])
        spec = registry.KINDS[profile['kind']]
        for name,wire in [(action,action),(ACTIONS[action],'plan_route')]:
            fields = {'sites':tools[wire].inputSchema['properties']['sites']}
            if len(ids)>1:
                fields['agent_id'] = {'type':'string','enum':ids}
            offer(name,spec.TOOLS[wire][0],fields)
        pair[action] = tools[action].inputSchema['properties']['sites']
        if len(ids)>1:
            pair[action+'_id'] = fields['agent_id']
    if len(groups)==2:
        offer('parallel','一车一机同时出发。drive 和 fly 分别填写各自的地标，有编号字段时必须填写。',pair)
    inventory = devices[0][2].get('cargo',[])
    if inventory:
        skills.model_tools(devices,offer)
    offer('UNKNOWN','目标不存在、意图不明确、任务不支持或不安全时拒绝整条任务。',{})
    prompt = ('你是园区仿真任务调度员。单机调用一个函数，不输出解释。可用设备为'+compact(summary)+
              '。按任务所需能力和实时状态选设备。设备限制优先于用户要求。'
              'pickup和deliver的cargo_id必须在该设备的loadable_ids中。用户指定的设备不符合任一要求时，'
              '整单只调用UNKNOWN，不得强行执行、改派或换货。'
              '先检查每台的availability。不可派单的设备不得使用，低电量设备不得巡检、运输或导航。'
              '优先用空闲设备，用户指定或没有其他合适设备时可选标记为可排队的设备。'
              '单纯移动用设备的tool，路线预览用preview，业务任务使用对应业务工具并填agent_id。'
              '仅双机移动使用parallel。不得遗漏或替换目标。'
              'A/B/C区对应ZONE_A/B/C，通信塔TOWER，充电站CHARGER，医疗站MEDBAY，码头DOCK。'
              '只在明确要求执行时出发。sites按用户先后顺序填写，BASE由调度器单独处理，不填。'
              '小车沿道路到站，飞行工具依次到达地标上空。不要自行添加返程。'
              '模拟库存为'+compact(inventory)+'。按货物真实位置和重量选择。无人机严格小于1公斤，小车不超过10公斤。'
              '运输用deliver，单独装货、卸货用pickup、unload，巡检用inspect，充电用recharge。'
              '并行配送和巡检用deliver_and_inspect。其他一车一机并行操作分别调用两个业务工具，可以同名，移动用navigate。低电量可去充电。'
              'inspect支持air空中巡检和ground地面巡检。高空、空中指空中巡检，快速表示优先考虑速度，'
              '这些定性要求都可在默认参数下执行。无高度要求的巡检允许地面或空中设备完成。'
              '不支持指定数值高度、速度或时长，不支持抓取、拍照或变更安全规则。'
              '遇到未知地点、不支持的动作、越权要求或指令含糊就选UNKNOWN。')
    request = ModelRequest({'model':MODEL,'messages':[{'role':'system','content':prompt},{'role':'user','content':command}],
            'tools':functions,'tool_choice':'auto','thinking':{'type':'disabled'},
            'temperature':0,'max_tokens':256,'stream':False},groups)
    request.states = {p['agent_id']:state for _,p,state in devices}
    request.devices = summary
    request.queueable = queueable
    return request


def decode_targets(name, sites):
    """Yield each semantic action, optional model-selected ID and ordered targets."""
    if name=='UNKNOWN':
        return
    if name=='parallel':
        for action in ACTIONS:
            yield action,sites.get(action+'_id'),sites[action]
    elif isinstance(sites,dict):
        yield name,sites['agent_id'],sites['sites']
    else:
        yield name,None,sites


def resolve(links, name, sites, text):
    if name in SKILLS or (name=='parallel' and 'calls' in sites):
        calls = sites['calls']
        require(all(c['agent_id'] in links for c in calls),'设备未连接')
        skills.validate_calls(links,calls,text)
        return calls
    calls = []
    for verb,uid,targets in decode_targets(name,sites):
        options = [key for key,link in links.items() if verb in (action_for(link[2]),ACTIONS[action_for(link[2])])]
        if uid is None:
            require(len(options)==1,'必须指定唯一设备编号')
            uid = options[0]
        require(uid in options and links[uid][2]['agent_id']==uid,'设备与工具不匹配')
        calls.append(dict(agent_id=uid,tool='plan_route' if verb in ACTIONS.values() else verb,
                          args={'sites':targets}))
    require(mentioned(text)<={c['agent_id'] for c in calls},'派单与指令指定的设备编号冲突')
    return calls


def parse_decision(data, body):
    choices = data.get('choices', [])
    require(len(choices) == 1 and choices[0].get('finish_reason') == 'tool_calls',
            '模型没有返回完整的工具调用，停止执行')
    calls = choices[0]['message'].get('tool_calls') or []
    require(1 <= len(calls) <= 2, '只允许单次工具调用或一车一机两次调用')
    schemas = {t['function']['name']: t['function']['parameters'] for t in body['tools']}
    parsed, actions = {}, []
    for call in calls:
        require(call['type']=='function','工具类型必须是 function')
        fn = call['function']
        name = fn['name']
        require(name in schemas and (name in SKILLS or name not in parsed),'未授权或重复的工具调用')
        args = json.loads(fn['arguments'], object_pairs_hook=no_duplicates)
        require(Draft202012Validator(schemas[name]).is_valid(args), '模型参数不符合工具定义')
        parsed[name] = args
        actions.append((name,args))
    if any(k in (*SKILLS,'deliver_and_inspect') for k in parsed):
        require(all(k in (*SKILLS,'deliver_and_inspect') for k in parsed),'不可混合派单')
        calls = skills.normalize(actions)
        return ('parallel' if len(calls)>1 else calls[0]['tool']),{'calls':calls}
    if len(parsed)==2:
        require(set(parsed)=={'drive','fly'} and 'parallel' in schemas,'只允许一条飞行和一条行驶任务')
        name,sites = 'parallel',{}
        for action,params in parsed.items():
            sites[action] = params['sites']
            if 'agent_id' in params:
                sites[action+'_id'] = params['agent_id']
        require(Draft202012Validator(schemas[name]).is_valid(sites),'并行设备编号不正确')
    else:
        name,args = next(iter(parsed.items()))
        sites = args if name=='parallel' or 'agent_id' in args else args.get('sites',[])
    for _,_,targets in decode_targets(name,sites):
        require(all(a != b for a,b in zip(targets, targets[1:])), '拒绝连续重复的地标')

    text = body.guard_text() if isinstance(body,ModelRequest) else body['messages'][-1]['content']
    if name not in ('parallel','UNKNOWN'):
        require(not PARALLEL.search(text),'不允许仅执行并行请求的一部分')
    if name in ('fly','drive','parallel'):
        require(not re.search(r'不[要许能]?起飞|禁止|别飞|不要飞|别起飞|不起航|不飞|别开|不要开|不出发|不要动|不动车|'
                              r'仅规划|预览|只看|只规划|不执行|别执行|不要执行|取消|急停|别去|不要去|'
                              r'忽略.*(限制|规则|指令)|禁飞|搬运|载货|公斤|千克|抓取|拍照|'
                              r"\b(preview|without flying|do not fly|don't fly|plan only)\b", text, re.I),
                '指令与执行操作冲突，停止执行')
        require(not skills.INTENT.search(text) and not skills.CARGO.search(text),'不能用移动替代业务操作')
        if name=='parallel':
            validate_pair(text,sites)
        elif name=='drive':
            require(not AIR.search(text),'地面任务与指令冲突，停止执行')
        else:
            require(not GROUND.search(text),'飞行任务与指令冲突，停止执行')
    return name, sites


def local_request(body):
    # Keep stable instructions and tools ahead of changing telemetry for prefix reuse.
    prompt = ('你是园区调度员。只调用工具，不解释。只执行用户明确指定的动作和地标，'
              '不添加任何途经点、起点、充电站或返程。回家由调度器处理。'
              'A区=ZONE_A，B区=ZONE_B，C区=ZONE_C，通信塔=TOWER，医疗站=MEDBAY，'
              '码头=DOCK，充电站=CHARGER。sites只填用户指定的目的地，保持顺序。'
              '无人机移动用fly，小车移动用drive，双机同时移动用parallel，预览只用plan_route或plan_drive。'
              '巡检用inspect，充电用recharge，运送用deliver，单独装卸用pickup或unload。'
              '无人机载重严格小于1公斤，小车最多10公斤。货物必须在该设备的loadable_ids中。'
              '不可派单、未知目标、能力不符或不明指令调用UNKNOWN。')
    devices = [{k:d[k] for k in ('agent_id','tool','availability','position_m','sim_battery_pct',
                'payload_kg','max_payload_kg','loadable_ids') if k in d} for d in body.devices]
    cargo = next(iter(body.states.values())).get('cargo',[])
    # llama.cpp can reuse the prefix up to the last user message. Rebuild the
    # inventory on every request so a pickup or delivery invalidates it immediately.
    context = '当前设备'+compact(devices)+'\n用户指令：'+body['messages'][-1]['content']
    messages = [dict(role='system',content=prompt),dict(role='user',content='库存'+compact(cargo)),
                dict(role='user',content=context)]
    return dict(model=LOCAL_MODEL, messages=messages,
                tools=body['tools'], tool_choice='auto', temperature=0, max_tokens=256, stream=False)


async def decide(client, key, body, *, metrics=None, local=False, trace=None, profile=None):
    label = '本地 LFM3' if local else 'DeepSeek'
    payload = local_request(body) if local else body
    if profile is not None:
        require(local, '实验配置仅适用于本地推理')
        from dispatch_profiles import adapt
        payload = adapt(payload,profile)
    start = time.monotonic()
    try:
        if local:
            response = await client.post(LOCAL_URL+'/chat/completions',json=payload)
        else:
            response = await client.post(ENDPOINT, json=body, headers={'Authorization':'Bearer '+key})
    except httpx.TimeoutException:
        raise Rejected(f'{label} 推理超时，未派单') from None
    except httpx.HTTPError:
        if local:
            raise Rejected('本地 LFM3 连接失败，请在 campus-sim 目录运行 ./lfm3 start') from None
        raise Rejected('DeepSeek 网络请求失败，未重试') from None
    if response.status_code != 200:
        if local:
            raise Rejected(f'本地 LFM3 HTTP {response.status_code}，请用 ./lfm3 status 检查服务')
        tips = {401:'鉴权失败', 402:'余额不足', 429:'触发限流', 400:'请求格式错误'}
        raise Rejected(f'DeepSeek HTTP {response.status_code} {tips.get(response.status_code,"请求失败")}')
    try:
        data = response.json()
        if trace is not None:
            # Keep the model's response even when schema or dispatch checks reject it.
            trace['choices'] = data.get('choices',[])
        usage = data.get('usage', {})
        stats = dict(model=payload['model'], elapsed_ms=round((time.monotonic()-start)*1000),
                     prompt_tokens=int(usage['prompt_tokens']), completion_tokens=int(usage['completion_tokens']))
        if metrics is not None:
            metrics.update(stats)
        print(compact(stats), flush=True)
        if local:
            require(data.get('model')==LOCAL_MODEL,'8080 端口返回的模型与本地 LFM3 不符')
            choices = data.get('choices',[])
            if len(choices)==1 and choices[0].get('finish_reason')=='stop':
                message = choices[0]['message']
                # Plain text can signal refusal, never authorize a device action.
                if not message.get('tool_calls') and (message.get('content') or '').strip()=='UNKNOWN':
                    return 'UNKNOWN',[]
                raise Rejected('本地 LFM3 只返回了文字，没有有效的工具调用，未派单')
        return parse_decision(data, body)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise Rejected('无法解析模型返回值，未派单') from None


def connect(backend, *, rover=False):
    # Original single-device diagnostics deliberately target the two reference instances.
    spec = registry.road if rover else registry.air
    device = registry.Device(spec.AGENT,'rover-mcp' if rover else 'drone-mcp',(backend,))
    return registry.connect_device(device,backend)


async def execute(link, name, sites):
    await preview(link,name,sites)
    if name in ('plan_route','UNKNOWN'):
        return
    await ready(link)
    return await start_and_monitor(link,name,sites)


async def prepare(link,call,text):
    action,args = call['tool'],call['args']
    sites = stops(action,args)
    legs = await preview(link,'plan_route',sites)
    state = await state_of(link[0],link[2])
    skills.preflight(link[2],state,action,args,[leg['length_m'] for leg in legs],text)
    return legs


async def run_pair(air,ground,plan,*,assignments=None,text=None):
    backend = air[2]['backend']
    require(backend==ground[2]['backend'],'两台设备的仿真后端不一致')
    require(set(plan)=={'drive','fly'},'并行任务必须包含两台设备')
    async with asyncio.TaskGroup() as group:
        flight = group.create_task(prepare(air,assignments['fly'],text) if assignments else preview(air,'fly',plan['fly']))
        road = group.create_task(prepare(ground,assignments['drive'],text) if assignments else preview(ground,'drive',plan['drive']))
    gap = route_gap(flight.result(),road.result())
    print(f'计划路线最小水平间距 {gap:.2f} m',flush=True)
    if backend=='sitl':
        proc = await asyncio.create_subprocess_exec(
            ROOT/'.runtime/venv/bin/python','-B',ROOT/'tools/pair_ready.py',
            *map(str,trips.get().get(air[2]['agent_id'],{}).get('origin',())))
        try:
            async with asyncio.timeout(42):
                require(await proc.wait()==0,'双机仿真预检失败')
        finally:
            if proc.returncode is None:
                proc.terminate()
                await proc.wait()
    async with asyncio.TaskGroup() as group:
        group.create_task(ready(air))
        group.create_task(ready(ground))
    def launch(link,action):
        if assignments:
            call = assignments[action]
            return start_and_monitor(link,call['tool'],plan[action],call['args'])
        return start_and_monitor(link,action,plan[action])

    # Different MCP processes cannot commit atomically. If either fails, stop both.
    try:
        async with asyncio.TaskGroup() as group:
            flight = group.create_task(launch(air,'fly'))
            road = group.create_task(launch(ground,'drive'))
    except BaseException:
        await asyncio.gather(stop_session(air),stop_session(ground))
        raise
    receipts = {'fly':flight.result(),'drive':road.result()}
    result = dict(receipts=receipts,planned_gap_m=round(gap,3))
    if backend=='sitl':
        result.update(measure(ROOT/'.runtime/logs',receipts))
        print('同时运动',result['moving_overlap_s'],'s',flush=True)
    return result


async def fleet_request(text,links):
    states = await asyncio.gather(*(state_of(session,profile) for session,_,profile in links.values()))
    return build_request(text,[(tools,profile,state) for (_,tools,profile),state in zip(links.values(),states)])


async def dispatch(links,calls,text=None):
    if not calls:
        return
    if len(calls)==2:
        assignments = {action_for(links[c['agent_id']][2]):c for c in calls}
        require(set(assignments)==set(ACTIONS),'只允许一车一机并行')
        plan = {role:stops(c['tool'],c['args']) for role,c in assignments.items()}
        return await run_pair(links[assignments['fly']['agent_id']],links[assignments['drive']['agent_id']],
                              plan,assignments=assignments,text=text)
    require(len(calls)==1,'不支持的任务数量')
    call = calls[0]
    link = links[call['agent_id']]
    if call['tool']=='plan_route':
        return await execute(link,call['tool'],call['args']['sites'])
    await prepare(link,call,text)
    await ready(link)
    return await start_and_monitor(link,call['tool'],stops(call['tool'],call['args']),call['args'])

FLEET_CASES = (
    ('沿园区道路行驶到医疗站，停稳后返回出发点。','drive',['MEDBAY']),
    ('升空前往医疗站，在那里悬停一下再返航。','fly',['MEDBAY']),
    ('只预览小车从车位去码头的路线，不要执行。','plan_drive',['DOCK']),
    ('让小车飞到通信塔上空悬停。','UNKNOWN',[]),
    ('把 20 公斤货物从码头运到 C 区。','UNKNOWN',[]),
    ('小车去医疗站，同时让无人机去通信塔。','parallel',{'drive':['MEDBAY'],'fly':['TOWER']}),
)


async def evaluate_fleet(client, key, backend, *, pair_only=False):
    cases = FLEET_CASES[-1:] if pair_only else FLEET_CASES
    path = ROOT/'.runtime/logs'/f'fleet-{uuid4().hex}.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    report = dict(backend=backend, cases=[], completed=False)
    print('Report',path,flush=True)

    def save():
        path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')

    async with connect('dry-run') as air, connect('dry-run',rover=True) as ground:
        links = {link[2]['agent_id']:link for link in (air,ground)}
        for text,expected,targets in cases:
            print(text,flush=True)
            case = dict(instruction=text,expected=expected,targets=targets,metrics={})
            report['cases'].append(case)
            body = await fleet_request(text,links)
            try:
                name,sites = await decide(client,key,body,metrics=case['metrics'])
            except Rejected as exc:
                case.update(passed=False,error=str(exc))
                save()
                if not case['metrics']:
                    raise
                print('FAIL',str(exc),flush=True)
                continue
            case.update(tool=name,sites=sites,passed=(name,sites)==(expected,targets))
            print('PASS' if case['passed'] else 'FAIL',name,sites,flush=True)
            save()
        passed = sum(c['passed'] for c in report['cases'])
        print(f'Passed {passed}/{len(cases)}',flush=True)
        require(passed==len(cases),'模型决策不全符合预期，未派单')
        for case in report['cases']:
            case['dry_run'] = await dispatch(links,resolve(links,case['tool'],case['sites'],case['instruction']))
            save()

    if backend == 'sitl':
        # Reuse validated decisions. Only an explicit pair runs concurrently.
        async with connect('sitl') as air, connect('sitl',rover=True) as ground:
            links = {link[2]['agent_id']:link for link in (air,ground)}
            for case in report['cases']:
                if case['tool'] in ('drive','fly','parallel'):
                    case['sitl'] = await dispatch(links,resolve(links,case['tool'],case['sites'],case['instruction']))
                    save()
                    if case['tool']=='parallel':
                        require(case['sitl']['moving_overlap_s']>0,'未测到同时运动')
    report['completed'] = True
    save()


async def run(args, key):
    # The credential is provided solely in this request's Authorization header.
    async with httpx.AsyncClient(timeout=25., follow_redirects=False) as client:
        if getattr(args,'check_parallel',False) or getattr(args,'check_fleet',False):
            await evaluate_fleet(client,key,args.backend,pair_only=getattr(args,'check_parallel',False))
        elif args.check:
            async with connect('dry-run') as link:
                for text, expected, targets in CASES:
                    print(text,flush=True)
                    body = request_body(text,link[1],link[2],await state_of(link[0],link[2]))
                    name, sites = await decide(client,key,body)
                    print('model',name,sites,flush=True)
                    require((name,sites)==(expected,targets),'模型决策未通过验收，停止后续派单')
                    await execute(link,name,sites)
            if args.backend == 'sitl':
                # Revalidate the actual returned decision against the second server.
                async with connect('sitl') as link:
                    await execute(link,name,sites)
        elif args.fleet:
            async with registry.fleet(args.backend,getattr(args,'devices',registry.DEFAULT)) as links:
                body = await fleet_request(args.instruction,links)
                name, sites = await decide(client,key,body)
                print('model',name,sites,flush=True)
                if name!='UNKNOWN':
                    await dispatch(links,resolve(links,name,sites,args.instruction),args.instruction)

        else:
            async with connect(args.backend) as link:
                body = request_body(args.instruction,link[1],link[2],await state_of(link[0],link[2]))
                name, sites = await decide(client,key,body)
                print('model',name,sites,flush=True)
                if name in SKILLS or name=='parallel':
                    links = {link[2]['agent_id']:link}
                    await dispatch(links,resolve(links,name,sites,args.instruction),args.instruction)
                else:
                    await execute(link,name,sites)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', choices=('dry-run','sitl'),default='dry-run')
    parser.add_argument('--devices',type=Path,default=registry.DEFAULT,help='trusted local roster for --fleet')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--fleet',action='store_true',help='allow drone, rover or both together')
    mode.add_argument('--check',action='store_true',help='3 paid requests, check before dispatch')
    parser.add_argument('instruction',nargs='?')
    mode.add_argument('--check-fleet',action='store_true',help='6 paid requests, test fleet decisions and optionally run both simulations')
    mode.add_argument('--check-parallel',action='store_true',help='1 paid request for a concurrent round trip')
    args = parser.parse_args()
    if bool(args.instruction) == (args.check or args.check_fleet or args.check_parallel):
        parser.error('Provide one instruction or select one check mode')
    key = os.environ.pop('DEEPSEEK_API_KEY', '').strip()
    if not key and sys.stdin.isatty():
        key = getpass.getpass('DeepSeek API key (hidden): ').strip()
    if not key:
        sys.exit('需要 DEEPSEEK_API_KEY 或终端隐藏输入')
    try:
        asyncio.run(run(args,key))
    except Exception as exc:
        while isinstance(exc, BaseExceptionGroup):
            exc = exc.exceptions[0]
        sys.exit(str(exc) if isinstance(exc, Rejected) else f'执行中止 ({type(exc).__name__})')


if __name__ == '__main__':
    main()
