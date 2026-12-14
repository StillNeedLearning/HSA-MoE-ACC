"""Local-only input variants. Never reads commands to choose tools or assignments."""
from copy import deepcopy

# All profiles leave the canonical schema and production parser untouched.
PROFILES = {
    'baseline': (),
    'rules': ('rules',),
    'short': ('short',),
    'lean': ('lean',),
    'lean-rules': ('lean','rules'),
    'native': ('required',),
    'native-lean': ('required','lean','rules'),
    'single': ('single',),
    'single-rules': ('single','rules'),
    'english': ('english',),
    'english-lean': ('english','lean'),
    'compact': ('compact',),
    'compact-rules': ('compact','rules'),
    'compact-native': ('compact','rules','required'),
    'skills': ('skills','rules'),
    'skills-native': ('skills','rules','required'),
    'concise-tools': ('concise',),
    'concise-native': ('concise','required','rules'),
    'catalog': ('catalog','concise','rules'),
    'catalog-compact': ('catalog','compact','rules'),
    'catalog-required': ('catalog','compact','rules','required'),
    'qwen': ('qwen',),
}

RULES = ('先核对指定设备、地点、库存和实时可用性。设备不可用且没有被指定时才考虑其他可用设备。'
         '单纯到达不含巡检或充电。配送必须同时满足货物编号、重量、取货地点、可装清单和设备限制。'
         '不得自行补地点或动作。多项任务必须全部可行。条件不满足、信息不足或超出工具能力时仅调用UNKNOWN。')
SHORT = ('只调用工具，按用户明确指定的动作、设备和地点顺序执行，不增补。移动用fly或drive。'
         'A/B/C区=ZONE_A/B/C，医疗站=MEDBAY，充电站=CHARGER，通信塔=TOWER，码头=DOCK。'
         '以库存、loadable_ids和可用性为准。不支持或不明确时仅调用UNKNOWN。')
ENGLISH = ('Call tools only. Match the specified vehicle, action and sites exactly in order. '
           'No extra stops or return. A/B/C区=ZONE_A/B/C, 通信塔=TOWER, 医疗站=MEDBAY, 充电站=CHARGER, 码头=DOCK. '
           'Use fly or drive for visits, inspect for inspection, recharge to charge and deliver for transport. '
           'Respect availability, cargo location, loadable_ids and capacity (drone <1 kg, rover <=10 kg). '
           'If unclear, unsafe or impossible, call UNKNOWN only.')
DESCRIPTIONS = {
    'fly':'无人机依次到达指定地点。','drive':'小车沿道路依次前往指定地点。',
    'plan_route':'仅预览无人机路线。','plan_drive':'仅预览小车路线。',
    'parallel':'双机同时移动。','navigate':'指定设备移动。','inspect':'指定设备巡检。',
    'pickup':'取货装载。','unload':'卸下已装货物。','deliver':'从取货点运输到目的地。',
    'recharge':'设备前往充电站补能。','deliver_and_inspect':'双机并行配送和巡检。',
    'UNKNOWN':'无法执行时拒绝整单。',
}


def strip_docs(value):
    if isinstance(value,dict):
        return {k:strip_docs(v) for k,v in value.items() if k!='description'}
    if isinstance(value,list):
        return [strip_docs(v) for v in value]
    return value


def project_enums(schema,groups):
    # Only shorten the copy shown to the LLM. Run the full canonical schema
    # validation regardless of what a model inferred from a category name.
    if not isinstance(schema,dict):
        return
    if 'enum' in schema and all(isinstance(v,str) for v in schema['enum']):
        values=tuple(schema.pop('enum'))
        label=groups.setdefault(values,'E'+str(len(groups)+1))
        schema.update(type='string',description=label)
    for prop in schema.get('properties',{}).values():
        project_enums(prop,groups)
    project_enums(schema.get('items'),groups)


def adapt(request,profile):
    flags = PROFILES[profile]
    if not flags:
        return request
    data = deepcopy(request)
    msgs = data['messages']
    if 'english' in flags:
        msgs[0]['content']=ENGLISH
    if 'short' in flags:
        msgs[0]['content']=SHORT
    if 'rules' in flags:
        msgs[0]['content']+=RULES
    if 'single' in flags:
        msgs[-1]['content']=msgs[1]['content']+'\n'+msgs[-1]['content']
        del msgs[1]
    if 'qwen' in flags:
        data['chat_template_kwargs']={'enable_thinking':False}
    if 'required' in flags:
        data['tool_choice']='required'
    # Removing the convenience wrapper still permits two separate skill calls.
    if 'skills' in flags or 'compact' in flags:
        data['tools']=[t for t in data['tools'] if t['function']['name']!='deliver_and_inspect']
        msgs[0]['content']+='并行业务分别调用两个业务工具。'
    groups={}
    for entry in data['tools']:
        fn=entry['function']
        if 'lean' in flags or 'compact' in flags or 'concise' in flags:
            fn['parameters']=strip_docs(fn['parameters'])
        if 'lean' in flags or 'compact' in flags:
            fn.pop('description',None)
        if 'concise' in flags:
            fn['description']=DESCRIPTIONS.get(fn['name'],fn.get('description',''))
        if 'catalog' in flags:
            project_enums(fn['parameters'],groups)
    if groups:
        msgs[0]['content']+='参数说明中的取值集合如下，填写具体值。'+'。'.join(
            key+'='+','.join(values) for values,key in groups.items())
    if not any(t['function']['name']=='UNKNOWN' for t in data['tools']):
        raise ValueError('Missing refusal tool')
    return data
