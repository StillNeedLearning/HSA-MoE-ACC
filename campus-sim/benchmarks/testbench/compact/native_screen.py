"""E5/E6 experiments only. Keep the released Catalog and the benchmark untouched."""
from copy import deepcopy
import json
from jsonschema import Draft202012Validator

import ablation
from run import tb
from harness_v2.native import Catalog, PLACES, parameters
from device_io import no_duplicates
from parallel import require

# Original TB order. Include all skills and a same-utterance battery reversal.
SCREEN = (1,8,11,13,15,18,19,21,22,25,28,29,46,69,87,113,129,135,176,187,201,230,236,239)
SINGLES = ('E5-1','E5-2','E5-3','E5-4','E5-R','E5-D')
UNIFIED = ('E6-CN','E6-EN')


def show_tools(packet, signatures, compact):
    # Only replace what the model reads. llama.cpp still receives full definitions.
    for tool in packet['tools']:
        tool['function']['defer_loading'] = True
    lines = (json.dumps(fn, ensure_ascii=False, separators=(',',':') if compact else (', ',': '))
             for fn in signatures)
    packet['messages'][0]['content'] += '\n\n<tools>\n'+'\n'.join(lines)+'\n</tools>'
    return packet


def reduce_view(fn, edits):
    if '1' in edits:
        fn.pop('description', None)
    spec = fn['parameters']
    if 'R' in edits:
        spec.pop('required', None)
    for name, field in spec['properties'].items():
        if (('2' in edits and name in ('sites','source','destination')) or
                ('3' in edits and name == 'cargo_id') or ('D' in edits and name == 'agent_id')):
            target = field['items'] if name == 'sites' else field
            target.pop('enum', None)
            target.setdefault('type', 'string')
        if '4' in edits:
            field.pop('type', None)
            field.get('items', {}).pop('type', None)


class Dispatch(ablation.Lean):
    """Translate one native dispatch call per action. No access to the instruction on decode."""
    def __init__(self, view, english):
        super().__init__(view)
        names = {'无人机':'drone','小车':'rover'} if english else {}
        self.labels = {names.get(k,k):k for k in self.devices}
        self.sites = {k if english else v:v for k,v in PLACES.items()}
        fields = dict(agent_id=dict(enum=list(self.labels),type='string'),
                      action=dict(enum=[s for s in self.schemas if s != 'UNKNOWN'], type='string'),
                      sites=dict(type='array', items=dict(type='string')), cargo_id=dict(type='string'),
                      source=dict(type='string'), destination=dict(type='string'))
        self.dispatch = parameters(fields)
        self.dispatch['required'] = ['agent_id','action']
        rules = ('每个动作调用一次dispatch，不解释或增加任务。无法完整满足、未知或不明只调用UNKNOWN。'
                 'sites按原顺序。移动navigate，巡检inspect，充电recharge，预览plan_route，'
                 '配送deliver，单独装卸pickup或unload。核对库存、电量和载重。BASE为各自基地。')
        self.system = rules+'\n'+self.system.split('\n',1)[1]
        for k, label in PLACES.items():
            if k != 'BASE':
                self.system = self.system.replace(label+'(', label+'='+k+'(')
        for cn,en in {'无人机':'drone','小车':'rover'}.items():
            self.system = self.system.replace('\n'+cn, '\n'+cn+'='+en)
        self.system += '\n设备和地标填'+('英文码。' if english else '中文名。')

    def packet(self, text):
        p = super().packet(text)
        defs = [dict(name='dispatch', parameters=self.dispatch),
                dict(name='UNKNOWN', parameters=self.schemas['UNKNOWN'])]
        p['tools'] = [dict(type='function', function=deepcopy(d)) for d in defs]
        return show_tools(p, defs, compact=True)

    def decode(self, choice):
        translated = deepcopy(choice)
        for call in translated['message'].get('tool_calls') or []:
            fn = call['function']
            if fn['name'] == 'UNKNOWN':
                continue
            require(fn['name'] == 'dispatch', '未声明工具')
            args = json.loads(fn['arguments'], object_pairs_hook=no_duplicates)
            require(Draft202012Validator(self.dispatch).is_valid(args), '派单参数不合规')
            fn['name'] = args.pop('action')
            args['agent_id'] = self.labels[args['agent_id']]
            for k in ('source','destination'):
                if k in args:
                    require(args[k] in self.sites, '地标未登记')
                    args[k] = self.sites[args[k]]
            if 'sites' in args:
                require(all(x in self.sites for x in args['sites']), '地标未登记')
                args['sites'] = [self.sites[x] for x in args['sites']]
            fn['arguments'] = json.dumps(args, ensure_ascii=False)
        return super().decode(translated)


def prepare(case, name):
    view = tb.scene(case)
    text = case['text']
    if name in UNIFIED:
        codec = Dispatch(view, name == 'E6-EN')
        return codec, codec.packet(text)
    if name == 'V2':
        codec = Catalog(view)
        return codec,codec.packet(text)
    combined = name.startswith('E5-5-')
    edits = name.rsplit('-',1)[-1]
    if not (name == 'E5-0' or name in SINGLES or (combined and set(edits) <= set('1234RD') and edits)):
        raise ValueError(name)
    codec = ablation.Lean(view) if combined else Catalog(view)
    packet = deepcopy(codec.packet(text))
    defs = [deepcopy(tool['function']) for tool in packet['tools']]
    for fn in defs:
        reduce_view(fn, edits)
    return codec, show_tools(packet, defs, compact=combined)
