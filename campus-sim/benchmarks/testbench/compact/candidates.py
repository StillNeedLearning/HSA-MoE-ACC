"""TB-240 candidates. Build one request from a snapshot and unmodified user text."""
import json

import e8
from ablation import Lean
from e7 import StrictCatalog
from harness_v2.compact import xy
from harness_v2.native import PLACES, SITES, SYSTEM
from model_config import LOCAL_MODEL
from operations import fits_payload

# Total context of the reported runs, configured separately on the server.
WINDOWS = {'M-work': 8192, 'E7-neutral': 8192, 'B-loaders': 768,
           'B-work': 768, 'B-neutral': 768, 'short512': 512}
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


class Candidate(StrictCatalog):
    """Reuse E7's XML grammar and decoder, including both refusal forms."""

    def __init__(self, view, variant):
        if variant not in WINDOWS:
            raise ValueError(variant)
        self.variant = variant
        super().__init__(view)
        if variant == 'E7-neutral':
            prefix = super().packet('')['messages'][0]['content']
        elif variant == 'M-work':
            tools = '\n'.join(e8.medium_view(self.schemas))
            prefix = self.system + '\n' + e8.common_values(self.schemas) + '\n\n<tools>\n' + tools + '\n</tools>'
        else:
            prefix = self._cargo_prefix()
        self.prompt = prefix + '\n' + self.state + readiness(view, self.devices, variant)

    def _context(self, view, names):
        if self.variant == 'E7-neutral':
            return super()._context(view, names)
        if self.variant == 'M-work':
            return Lean._context(view, names)
        return cargo_context(view, names, self.variant == 'short512')

    def _cargo_prefix(self):
        # One field order for the signatures, GBNF and XML decoder.
        for name in ('pickup', 'deliver'):
            schema = self.schemas[name]
            fields = schema['properties']
            if list(fields)[:2] != ['agent_id', 'cargo_id']:
                raise ValueError('Unexpected cargo signature')
            order = ['cargo_id', 'agent_id', *list(fields)[2:]]
            schema.update(properties={k: fields[k] for k in order}, required=order)
        labels = list(self.devices)
        signatures = {}
        for name, schema in self.schemas.items():
            fields = schema['properties']
            if name != 'UNKNOWN' and fields['agent_id']['enum'] != labels:
                raise ValueError('This layout requires shared device choices')
            signatures[name] = [k + ('[]' if f.get('type') == 'array' else '') for k, f in fields.items()]
        return self.system + '\nagent_id=' + compact(labels) + '\n\n<tools>\n' + compact(signatures) + '\n</tools>'

    def messages(self, text):
        return [dict(role='system', content=self.prompt), dict(role='user', content='用户指令：' + text)]

    def packet(self, text, *, prompt_tokens=None):
        """For short512, measure messages(text) after applying the model's template."""
        limit = 256
        if self.variant == 'short512':
            if type(prompt_tokens) is not int or not 0 < prompt_tokens < 512:
                raise ValueError('Expected a positive template count below 512')
            limit = min(limit, 512 - prompt_tokens)
        return dict(messages=self.messages(text), temperature=0, max_tokens=limit, stream=False,
                    model=LOCAL_MODEL, grammar=self.grammar())
