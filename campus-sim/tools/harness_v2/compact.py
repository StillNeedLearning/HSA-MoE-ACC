"""Stateless, one-turn campus planner. Only the model sees the user's instruction."""
from collections import Counter, defaultdict
import json

from device_io import no_duplicates
from layout import NAMES, POINTS, SITES
from operations import fits_payload
from parallel import Rejected, require
from .devices import SKILLS, MAX_STEPS, capabilities, check_call
from .native import role

VARIANTS = ('AB', 'BB', 'AA', 'BA')
INTRO = '园区派单。只输出用户要求的动作，完成即停，不重复或添加任务。无法全部满足、未知或不明则整单拒绝。单机按序，跨机并行。预览不执行。'
FORMAT = {
    'A': '只输出JSON。tasks数组每项含device、action及对应参数，sites为有序数组。拒绝只输出{"refusal":"UNKNOWN"}。',
    'B': '只输出英文，每行动作按device action 参数顺序用空格分隔，sites按序展开。拒绝只输出UNKNOWN。'
}
VERBS = {'navigate':'移动', 'inspect':'巡检', 'plan_route':'预览', 'recharge':'充电',
         'pickup':'取货', 'unload':'卸货', 'deliver':'配送'}
DEST = [key for key in SITES if key != 'BASE']
REFUSAL = {'refusal':'UNKNOWN'}


def xy(values):
    return '(' + ','.join(f'{v:g}' for v in values[:2]) + ')' if values else '?'


def fields(tool):
    return ['cargo' if k == 'cargo_id' else k for k in SKILLS[tool].fields]


class Compact:
    """Bind the two independent representation choices to one observed scene."""

    def __init__(self, view, variant='AB'):
        require(variant in VARIANTS and view.links, '无效模式或空设备列表')
        self.variant = variant
        self.links = dict(view.links)
        kinds = {u: role(self.links[u][2]) for u in sorted(self.links)}
        counts = Counter(kinds.values())
        aliases = {'小车':'rover', '无人机':'drone'}
        names = {u: aliases.get(k, u) if counts[k] == 1 else u for u, k in kinds.items()}
        self.devices = {d:u for u,d in names.items()}
        require(len(self.devices) == len(names), '设备别名冲突')
        self.limit = MAX_STEPS * len(names)
        self.cargo = [i['id'] for i in view.cargo]
        profiles = {d:self.links[u][2] for d,u in self.devices.items()}
        self.tools = {d:capabilities(self.links[u]) for d,u in self.devices.items()}
        require(all(self.tools.values()), '没有可调用技能')
        self.actions = [k for k in VERBS if any(k in ts for ts in self.tools.values())]
        verbs = '，'.join(VERBS[t] + ' '.join([t, *fields(t)]) for t in self.actions) + '。'
        places = '东北坐标 ' + ' '.join(NAMES[k].replace(' ', '')+'='+k+xy(SITES[k]) for k in DEST)
        devices = []
        states = []
        for d,u in self.devices.items():
            p, s = profiles[d], view.states[u]
            skills = '' if len(self.tools[d]) == len(self.actions) else '仅' + ','.join(self.tools[d])
            devices.append(kinds[u]+'='+d+xy(p.get('home_m', SITES['BASE']))+skills)
            states.append(f"{d} {view.available(u)}{round(s['sim_battery_pct'])}%@{xy(s['position_m'])}")
        if variant[1] == 'A':
            mass = '载重：' + ' '.join(d + ('<' if p['payload_limit_exclusive'] else '≤')
                                    + f"{p['max_payload_kg']}kg" for d,p in profiles.items())
        else:
            eligible = defaultdict(list)
            for item in view.cargo:
                # A mass relation only. Do not rank devices, infer intent or filter by initial charge.
                eligible[tuple(d for d,p in profiles.items() if fits_payload(p, item['kg']))].append(item['id'])
            mass = '仅按重量可运：' + ' '.join(','.join(ids)+'='+('/'.join(ds) or '无')
                                         for ds,ids in sorted(eligible.items()))
        stock = ' '.join(f"{i['id']}={i['label']}{i['kg']}kg@" +
                         (i['site'] or names.get(i['carrier'], i['carrier'])) for i in view.cargo)
        self.system = '\n'.join([INTRO, FORMAT[variant[0]], verbs, places, '基地BASE各自独立 '+' '.join(devices), mass])
        self.state = stock + '\n' + ' '.join(states)

    def messages(self, text):
        return [dict(role='system', content=self.system),
                dict(role='user', content=self.state + '\n用户指令：' + text)]

    def schema(self):
        """IF-01 subset. Exclusivity and per-action fields are checked by decode()."""
        require(self.variant[0] == 'A', 'IF-01 Schema 仅支持 JSON 方案')
        def choice(values):
            return dict(type='string', enum=list(values))
        props = dict(device=choice(self.devices), action=choice(self.actions),
                     sites=dict(type='array', items=choice(SITES), minItems=1, maxItems=16),
                     cargo=choice(self.cargo), source=choice(DEST), destination=choice(DEST))
        task = dict(type='object', properties=props, required=['device','action'], additionalProperties=False)
        return dict(type='object', additionalProperties=False, properties=dict(
            tasks=dict(type='array', items=task, minItems=1, maxItems=self.limit),
            refusal=choice(['UNKNOWN'])))

    def grammar(self):
        """Mirror the same closed vocabulary and action arities in both llama.cpp formats."""
        obj = self.variant[0] == 'A'
        lit = json.dumps
        def value(v):
            return lit(lit(v) if obj else v)
        def enum(items):
            return ' | '.join(map(value, items))
        sep = lit(',' if obj else ' ')
        rules = ['site ::= '+enum(DEST), 'point ::= '+enum(POINTS), 'cargo ::= '+enum(self.cargo)]
        rules.append('points ::= point ('+sep+' point){0,15}')
        rules.append('route ::= '+value('BASE')+' | site ('+sep+' site){0,14} ('+sep+' (site | '+value('BASE')+'))?')
        alternatives = []
        for d, tools in self.tools.items():
            for tool in tools:
                begin = '{"device":"'+d+'","action":"'+tool+'"' if obj else d+' '+tool
                parts = [lit(begin)]
                for field in fields(tool):
                    label = ',"'+field+'":' if obj else ' '
                    if field == 'sites':
                        parts.extend([lit(label + ('[' if obj else '')), 'points' if tool == 'inspect' else 'route'])
                        if obj:
                            parts.append(lit(']'))
                    else:
                        parts.extend([lit(label), 'cargo' if field == 'cargo' else 'site'])
                if obj:
                    parts.append(lit('}'))
                alternatives.append(' '.join(parts))
        rules.append('task ::= ' + ' | '.join(alternatives))
        body = 'task (' + lit(',' if obj else '\n') + ' task){0,' + str(self.limit-1) + '}'
        if obj:
            body = lit('{"refusal":"UNKNOWN"}')+' | '+lit('{"tasks":[')+' '+body+' '+lit(']}')
        else:
            body = '"UNKNOWN" | '+body
        return '\n'.join(['root ::= ('+body+r') ("\n")?', *rules])+'\n'

    def decode(self, raw):
        require(isinstance(raw, str) and 0 < len(raw) <= 8192, '输出为空或过长')
        if self.variant[0] == 'A':
            try:
                packet = json.loads(raw, object_pairs_hook=no_duplicates)
            except (ValueError, RecursionError) as exc:
                raise Rejected('JSON 无效') from exc
            if packet == REFUSAL:
                return REFUSAL.copy()
            require(isinstance(packet, dict) and set(packet) == {'tasks'}, '无效任务列表')
            rows = packet['tasks']
        else:
            raw = raw.removesuffix('\n')
            if raw == 'UNKNOWN':
                return REFUSAL.copy()
            rows = []
            for line in raw.split('\n'):
                tokens = line.split(' ')
                require(len(tokens) >= 2 and all(tokens), '指令行无效')
                d, tool, *values = tokens
                require(tool in self.actions, '技能无效')
                if SKILLS[tool].route:
                    values = [values]
                require(len(fields(tool)) == len(values), '技能参数数量错误')
                rows.append(dict(device=d, action=tool, **dict(zip(fields(tool), values))))
        require(isinstance(rows, list) and 1 <= len(rows) <= self.limit, '任务数量无效')
        tasks = []
        for row in rows:
            require(isinstance(row, dict) and row.get('action') in self.actions, '技能无效')
            d, tool = row.get('device'), row['action']
            require(isinstance(d, str) and d in self.devices and tool in self.tools[d], '设备或技能未授权')
            require(set(row) == {'device','action',*fields(tool)}, '参数与技能不匹配')
            args = {k:row[f] for k,f in zip(SKILLS[tool].fields, fields(tool))}
            if 'cargo_id' in args:
                require(args['cargo_id'] in self.cargo, '缺少货物')
            call = dict(agent_id=self.devices[d], tool=tool, args=args)
            check_call(call, self.links)
            tasks.append(call)
        return {'tasks':tasks}
