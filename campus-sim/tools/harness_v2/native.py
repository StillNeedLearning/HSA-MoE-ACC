"""One-shot native LFM3 tools. Only registered devices and business skills are exposed."""
from collections import Counter
from copy import deepcopy
import json

from jsonschema import Draft202012Validator

from device_io import no_duplicates
from layout import NAMES, SITES
import model_config
from operations import fits_payload
from parallel import require
from harness_v2.devices import MAX_STEPS, SKILLS, check_call

SYSTEM = ('你是园区调度员。只调用工具，不解释。只执行用户明确指定的动作和地点，不添加途经点、起点、充电站或返程。'
          'sites只填用户指定的目的地，保持顺序。移动用navigate，巡检用inspect，充电用recharge，路线预览用plan_route，'
          '运送用deliver，单独装卸用pickup或unload。核对设备、地点、货物和电量。无法完整满足、地点未知或要求不清只调用UNKNOWN。'
          '基地BASE是对应设备自己的基地。')
DESCRIPTIONS = {
    'navigate': '移动到指定地标', 'inspect': '巡检指定地标', 'plan_route': '仅预览路线，不移动',
    'recharge': '充电', 'pickup': '到取货点装载后待命', 'unload': '卸下已装货物',
    'deliver': '从取货点配送至目的地', 'UNKNOWN': '拒绝不支持的请求',
}
PLACES = {k: NAMES[k].replace(' ', '') for k in SITES}
CODES = {v: k for k, v in PLACES.items()}


def role(profile):
    if profile['can_fly']:
        return '无人机'
    return '小车' if profile.get('roads_only') else profile['kind']


def parameters(fields):
    return dict(type='object', properties=fields, required=list(fields), additionalProperties=False)


class Catalog:
    """Bind the reply to the exact names and schemas offered before inference."""

    def __init__(self, view):
        self.links = view.links
        counts = Counter(role(p) for _, _, p in self.links.values())
        names = {u: role(p) if counts[role(p)] == 1 else u
                 for u, (_, _, p) in sorted(self.links.items())}
        self.devices = {label: uid for uid, label in names.items()}
        require(len(self.devices) == len(names) and len(CODES) == len(PLACES), '设备或地标重名')
        self.schemas = {}
        for skill in SKILLS:
            agents = [u for u in names if skill in self.links[u][1]]
            if not agents:
                continue
            # The registry verifies the shared MCP contract. Copy fields separately:
            # source and destination can reference the same schema object.
            props = self.links[agents[0]][1][skill].inputSchema['properties']
            fields = dict(agent_id=dict(type='string', enum=[names[u] for u in agents]))
            for key, original in props.items():
                param = deepcopy(original)
                param.pop('description', None)
                if key == 'sites':
                    choices = param['items']['enum']
                    if skill in ('navigate', 'plan_route'):
                        choices.append('BASE')
                    param['items']['enum'] = [PLACES[s] for s in choices]
                elif key in ('source', 'destination'):
                    param['enum'] = [PLACES[s] for s in param['enum']]
                fields[key] = param
            self.schemas[skill] = parameters(fields)
        self.schemas['UNKNOWN'] = parameters({})
        self.system, self.state = self._context(view, names)

    @staticmethod
    def _context(view, names):
        places = ' '.join(PLACES[k] + str(xy) for k, xy in SITES.items() if k != 'BASE')
        stable = [SYSTEM, '地标(东,北)：' + places]
        stock = []
        for item in view.cargo:
            site, owner = item['site'], item['carrier']
            at = PLACES[site] if site else names.get(owner, owner)
            stock.append(f"{item['id']}={item['label']}{item['kg']}kg@{at}")
        current, telemetry = [' '.join(stock)], []
        for uid, label in names.items():
            p, d = view.links[uid][2], view.states[uid]
            limit = ('<' if p['payload_limit_exclusive'] else '≤') + str(p['max_payload_kg']) + 'kg'
            stable.append(f"{uid}={role(p)} 载重{limit} BASE={p.get('home_m', [0, 0])[:2]}")
            loadable = [i['id'] for i in view.cargo if i['site'] and not i['carrier']
                        and not d['payload_kg'] and fits_payload(p, i['kg'])]
            current.append(f"{uid}={role(p)}{limit} 可装=" + ','.join(loadable))
            pos = d.get('position_m')
            where = ' @' + str([round(x, 1) for x in pos]) if pos else ''
            payload = f" 已载{d['payload_kg']}kg" if d['payload_kg'] else ''
            telemetry.append(f"{label} {view.available(uid)}{round(d['sim_battery_pct'])}%{where}{payload}")
        return '\n'.join(stable), '\n'.join([*current, '; '.join(telemetry)])

    def packet(self, text):
        tools = [dict(type='function', function=dict(name=k, description=DESCRIPTIONS[k], parameters=s))
                 for k, s in self.schemas.items()]
        return dict(messages=[dict(role='system', content=self.system),
                              dict(role='user', content=self.state + '\n用户指令：' + text)],
                    tools=tools, tool_choice='auto', temperature=0, max_tokens=256, stream=False,
                    model=model_config.LOCAL_MODEL)

    def decode(self, choice):
        msg, finish = choice['message'], choice['finish_reason']
        calls = msg.get('tool_calls')
        content = msg.get('content')
        require(content is None or isinstance(content, str), '模型消息格式错误')
        content = (content or '').strip()
        if finish == 'stop' and calls in (None, []) and content == 'UNKNOWN':
            return dict(refusal='UNKNOWN')
        require(finish == 'tool_calls' and isinstance(calls, list) and not content
                and 1 <= len(calls) <= len(self.links) * MAX_STEPS, '需要完整的原生工具调用')
        tasks = []
        for call in calls:
            fn = call['function']
            name, raw = fn['name'], fn['arguments']
            require(call['type'] == 'function' and name in self.schemas and isinstance(raw, str),
                    '工具未声明或参数类型错误')
            args = json.loads(raw, object_pairs_hook=no_duplicates)
            require(Draft202012Validator(self.schemas[name]).is_valid(args), '工具参数与本次声明不符')
            if name == 'UNKNOWN':
                require(len(calls) == 1, '拒答不可混合派单')
                return dict(refusal='UNKNOWN')
            uid = self.devices[args.pop('agent_id')]
            for key in ('source', 'destination'):
                if key in args:
                    args[key] = CODES[args[key]]
            if 'sites' in args:
                args['sites'] = [CODES[s] for s in args['sites']]
            task = dict(agent_id=uid, tool=name, args=args)
            check_call(task, self.links)
            tasks.append(task)
        return dict(tasks=tasks)
