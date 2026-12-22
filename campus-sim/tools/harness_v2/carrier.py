"""Shared carrier-source prompt, strict XML decoder and frozen llama.cpp preset.

No testbench imports. The preset is tied to the LFM3 tokenizer and device catalog.
"""
from hashlib import sha256
import json
from pathlib import Path
import re

from model_config import LOCAL_MODEL
from operations import fits_payload
from parallel import Rejected, require
from .compact import xy
from .native import Catalog, PLACES, SITES, SYSTEM

PRESET_PATH = Path(__file__).resolve().parents[2] / 'benchmarks/testbench/compact/carrier-source.gbnf'
PRESET_SHA256 = '6de7fc81c529171daefadd0bc23f738f686dfaee1176ed02c81b6ec319f2cad8'
# The token-ID preset is specific to these tools, field orders and enumerations.
CATALOG = 'bc77b479d05f8286ab5efeb2b68cf84547f27c8733039869067b729d660fa743'


CLOSE = '</function>\n</tool_call>'
UNKNOWN = '<tool_call>\n<function=UNKNOWN>\n'+CLOSE
END = '\n</parameter>\n'
PARAM = re.compile(r'<parameter=([a-z_]+)>\n([^\n<>]+)\n</parameter>\n')


def literal(text):
    return json.dumps(text, ensure_ascii=False)


HEADER = re.compile(r'<tool_call>\n<function=([a-z_]+)>\n')


class XmlCatalog(Catalog):
    def parse_call(self, raw):
        if raw == UNKNOWN:
            return dict(name='UNKNOWN',arguments='{}')
        header = HEADER.match(raw)
        require(header is not None and raw.endswith(CLOSE), '工具标签不完整')
        name = header.group(1)
        require(name in self.schemas, '未声明的工具')
        fields = self.schemas[name]['properties']
        args = {}
        pos = header.end()
        for key in fields:
            match = PARAM.match(raw, pos)
            require(match is not None and match.group(1)==key, '缺参或字段顺序不符')
            value = match.group(2)
            if key == 'sites':
                try:
                    arr = json.loads(value)
                except (ValueError, RecursionError) as exc:
                    raise Rejected('地标数组无效') from exc
                require(isinstance(arr,list) and literal(arr)==value, '地标格式无效')
                value = arr
            args[key] = value
            pos = match.end()
        require(raw[pos:]==CLOSE, '多余字段或内容')
        return dict(name=name, arguments=literal(args))

    def decode(self, choice):
        msg = choice['message']
        raw = msg.get('content')
        require(choice.get('finish_reason')=='stop' and not msg.get('tool_calls')
                and not msg.get('reasoning_content') and isinstance(raw,str)
                and 0<len(raw)<=16384, '回复缺失、截断或含混杂内容')
        if raw == 'UNKNOWN':
            return super().decode(choice)
        calls = [dict(type='function',function=self.parse_call(part)) for part in raw.split('\n\n')]
        return super().decode(dict(finish_reason='tool_calls',message=dict(content='',tool_calls=calls)))


SHORT_SYSTEM = ('你是园区调度员。只调用工具，不解释。只按指令执行，sites仅按序填指定目的地，不加动作或地点。'
                '移动用navigate，巡检用inspect，充电用recharge，路线预览用plan_route，运送用deliver，'
                '单独装卸用pickup或unload。核对设备、地点、货物和电量。无法完整满足、地点未知或要求不清'
                '只调用UNKNOWN。基地BASE是对应设备自己的基地。')


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def readiness(view, devices, variant):
    states = {label: view.available(uid) for label, uid in devices.items()}
    low = [k for k, v in states.items() if v == '低电量']
    if not low or variant == 'B-loaders':
        return ''
    ready = '、'.join(k for k, v in states.items() if v == '空闲') or '无'
    actions = '执行巡检、运输或普通移动' if variant.endswith('-work') else ''
    return f'\n当前可直接出发{actions}的设备：{ready}，低电量=' + '、'.join(low)


def cargo_context(view, names, short):
    """Display loading compatibility by item without filtering tool choices."""
    places = []
    for code, pos in SITES.items():
        if code == 'BASE':
            continue
        label = PLACES[code]
        if short and (not label or label[-1].isdigit() or label[-1] in '+-.,()'):
            raise ValueError('Ambiguous compact landmark')
        places.append(label + (f'{pos[0]:g},{pos[1]:g}' if short else xy(pos)))
    fixed = [SHORT_SYSTEM if short else SYSTEM, '地标(东,北)：' + ' '.join(places)]
    loaders = {item['id']: [] for item in view.cargo}
    rows = []
    for uid, label in names.items():
        profile, state = view.links[uid][2], view.states[uid]
        bound = '<' if profile['payload_limit_exclusive'] else '≤'
        home = profile.get('home_m', [0, 0, 0])
        fixed.append(f"{label}{bound}{profile['max_payload_kg']}kg 基地{xy(home)}")
        pos = state['position_m']
        at = '基地' if short and pos is not None and list(pos) == list(home) else xy(pos)
        rows.append(f"{label} {view.available(uid)}{round(state['sim_battery_pct'])}%@{at}")
        for item in view.cargo:
            if (item['site'] and not item['carrier'] and not state['payload_kg']
                    and fits_payload(profile, item['kg'])):
                loaders[item['id']].append(label)
    stock = []
    for item in view.cargo:
        at = PLACES[item['site']] if item['site'] else names.get(item['carrier'], item['carrier'])
        eligible = '、'.join(loaders[item['id']]) or '无'
        stock.append(f"{item['id']}={item['label']}{item['kg']}kg@{at}可装={eligible}")
    return '\n'.join(fixed), '\n'.join([' '.join(stock), *rows])


def cargo_prefix(system, schemas, devices):
    # One field order for the signatures, GBNF and XML decoder.
    for name in ('pickup', 'deliver'):
        schema = schemas[name]
        fields = schema['properties']
        if list(fields)[:2] != ['agent_id', 'cargo_id']:
            raise ValueError('Unexpected cargo signature')
        order = ['cargo_id', 'agent_id', *list(fields)[2:]]
        schema.update(properties={k: fields[k] for k in order}, required=order)
    labels = list(devices)
    signatures = {}
    for name, schema in schemas.items():
        fields = schema['properties']
        if name != 'UNKNOWN' and fields['agent_id']['enum'] != labels:
            raise ValueError('This layout requires shared device choices')
        signatures[name] = [k + ('[]' if f.get('type') == 'array' else '') for k, f in fields.items()]
    return system + '\nagent_id=' + compact(labels) + '\n\n<tools>\n' + compact(signatures) + '\n</tools>'


def terminal_patterns(schemas, devices):
    """Mirror complete calls and A1 exits. Only the last call may abort."""
    def one_of(values):
        return '(?:' + '|'.join(map(re.escape, values)) + ')'

    calls, exits = [], []
    for name, schema in schemas.items():
        if name == 'UNKNOWN':
            continue
        prefix = re.escape(f'<tool_call>\n<function={name}>\n')
        for key, field in schema['properties'].items():
            prefix += re.escape(f'<parameter={key}>\n')
            if key == 'sites':
                point = one_of(map(literal, field['items']['enum']))
                head = r'\[(?:' + point + ', ){0,' + str(field['maxItems'] - 1) + '}'
                abort, value = head + r'"UNKNOWN"\]', head + point + r'\]'
            else:
                options = list(field['enum'])
                if name == 'deliver' and key == 'source':
                    options.extend(devices)
                abort, value = 'UNKNOWN', one_of(options)
            exits.append(prefix + abort + re.escape(END + CLOSE))
            prefix += value + re.escape(END)
        calls.append(prefix + re.escape(CLOSE))
    return re.compile('|'.join(calls)), re.compile('|'.join(exits))


def preset():
    grammar = PRESET_PATH.read_text(encoding='ascii')
    require(sha256(grammar.encode()).hexdigest() == PRESET_SHA256, 'carrier-source 语法版本不匹配')
    return grammar


def llama_packet(messages, max_tokens, grammar):
    return dict(messages=messages, temperature=0, max_tokens=max_tokens, stream=False,
                model=LOCAL_MODEL, grammar=grammar)


class CarrierSource(XmlCatalog):
    grammar = staticmethod(preset)

    def packet(self, text):
        return llama_packet(self.messages(text), 256, self.grammar())

    def __init__(self, view):
        super().__init__(view)
        prefix = cargo_prefix(self.system, self.schemas, self.devices)
        encoded = json.dumps(self.schemas, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()
        require(sha256(encoded).hexdigest() == CATALOG, '目录变化，需重新生成预置语法')
        self.prompt = prefix + '\n' + self.state + readiness(view, self.devices, 'B-work')
        self.call, self.abort = terminal_patterns(self.schemas, self.devices)

    def _context(self, view, names):
        return cargo_context(view, names, False)

    def messages(self, text):
        return [dict(role='system', content=self.prompt), dict(role='user', content='用户指令：' + text)]

    def parse_call(self, raw):
        fn = super().parse_call(raw)
        if fn['name'] == 'deliver':
            args = json.loads(fn['arguments'])
            if args['source'] in self.devices:
                require(args.pop('source') == args['agent_id'], '载货设备与派单设备不同')
                return dict(name='unload', arguments=literal(args))
        return fn

    def decode(self, choice):
        msg = choice['message']
        raw = msg.get('content')
        require(choice.get('finish_reason') == 'stop' and msg.get('role') == 'assistant'
                and isinstance(raw, str) and 0 < len(raw) <= 16384
                and not any(msg.get(k) for k in ('reasoning', 'reasoning_content',
                                                 'tool_calls', 'function_call', 'refusal')),
                '回复缺失、截断或混杂')
        if raw in ('UNKNOWN', UNKNOWN):
            return dict(refusal='UNKNOWN')
        parts = raw.split('\n\n')
        require(len(parts) <= 8 and all(self.call.fullmatch(p) for p in parts[:-1]),
                '调用过多或前序调用不完整')
        if self.abort.fullmatch(parts[-1]):
            return dict(refusal='UNKNOWN')
        require(self.call.fullmatch(parts[-1]), '末次调用不完整')
        return super().decode(choice)
