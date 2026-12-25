"""Inference adapter. One request. Never translate malformed output into an executable fallback."""
import time
import httpx
import model_config as config
from device_io import no_duplicates
from parallel import Rejected, require
from .devices import SKILLS, MAX_STEPS, grammar, check_call
from .native import Catalog

SYSTEM = f"""你是园区派单员，输出纯文本，格式为 设备编号 技能 参数。仅输出参与设备，每台一行。不同设备并行。同一设备依次使用多项技能时用英文分号隔开，不重复设备编号，最多{MAX_STEPS}步。不可执行时整单仅输出UNKNOWN。
sites表示按原顺序列出目的地编号，不能自行增加目标。BASE是该设备自己的基地，可作为navigate或plan_route的唯一或最后一个目的地。plan_route只预览，不与执行混用。navigate只移动，inspect巡检，recharge补能。deliver参数依次为货号、取货地、送达地。严格核对库存、设备、电量、载重和用户指定的要求。空中任务只选无人机。低电量时只允许预览、直接回BASE或充电，充电后可继续。未知地点、越权、能力不符、无法完成整条指令都输出UNKNOWN。
"""


def parse(raw, links, finish='stop'):
    require(finish=='stop','生成未完整结束')
    require(isinstance(raw,str) and 0<len(raw)<=4096,'输出为空或过长')
    if raw.strip()=='UNKNOWN':
        return {'refusal':'UNKNOWN'}
    rows=raw.strip().split('\n')
    require(1<=len(rows)<=len(links),'超出设备数量')
    tasks=[]
    for row in rows:
        fields=row.split(maxsplit=1)
        require(len(fields)==2,'非法指令行')
        uid,sequence=fields
        require(not any(c['agent_id']==uid for c in tasks),'设备重复')
        steps=sequence.split(';')
        require(len(steps)<=MAX_STEPS,'单机任务步数过多')
        for step in steps:
            parts=step.split()
            require(parts and parts[0] in SKILLS,'非法指令行')
            name,*values=parts
            skill=SKILLS[name]
            if skill.route:
                args={'sites':values}
            else:
                require(len(values)==len(skill.fields),'参数数量不符')
                args=dict(zip(skill.fields,values))
            call=dict(agent_id=uid,tool=name,args=args)
            check_call(call,links)
            tasks.append(call)
    return {'tasks':tasks}


def _prepare(snapshot,text,local):
    if local:
        catalog=Catalog(snapshot)
        return catalog.packet(text),catalog
    stable,current=snapshot.context()
    payload=dict(model=config.MODEL,thinking={'type':'disabled'},
        messages=[dict(role='system',content=SYSTEM+stable),
                  dict(role='user',content=current+'\n指令：'+text)],
        temperature=0,max_tokens=max(192,48*MAX_STEPS*len(snapshot.links)),stream=False)
    return payload,None


def request(snapshot,text,local=True):
    return _prepare(snapshot,text,local)[0]


async def infer(job,snapshot,key=None,client=None):
    local=job['engine']=='lfm3'
    payload,catalog=_prepare(snapshot,job['text'],local)
    url=config.LOCAL_URL+'/chat/completions' if local else config.ENDPOINT
    headers={} if local else {'Authorization':'Bearer '+key}
    start=time.perf_counter()
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=150 if local else 25,trust_env=False) as http:
                response=await http.post(url,json=payload,headers=headers)
        else:
            response=await client.post(url,json=payload,headers=headers)
        require(response.status_code==200, f'推理服务 HTTP {response.status_code}')
        data=response.json(object_pairs_hook=no_duplicates)
        if local:
            require(data.get('model')==config.LOCAL_MODEL,'本地推理服务的模型标识不符')
        choices=data['choices']
        require(len(choices)==1,'需要唯一模型输出')
        choice=choices[0]
        job['modelOutput']={'choices':choices}
        usage=data.get('usage',{})
        job['metrics'].update(model=payload['model'],elapsed_ms=round(1000*(time.perf_counter()-start)),
             prompt_tokens=usage.get('prompt_tokens'), completion_tokens=usage.get('completion_tokens'),
             recomputed_tokens=data.get('timings',{}).get('prompt_n'),
             decode_tps=data.get('timings',{}).get('predicted_per_second'))
        if catalog is not None:
            return catalog.decode(choice)
        require(not choice['message'].get('tool_calls'),'紧凑指令不能混入函数调用')
        return parse(choice['message']['content'], snapshot.links,choice['finish_reason'])
    except (AttributeError,KeyError,ValueError,TypeError,httpx.HTTPError) as exc:
        raise Rejected('推理请求或数据异常，未重试') from exc
