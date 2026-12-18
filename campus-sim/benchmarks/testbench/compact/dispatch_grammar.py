"""E6 follow-up. Use the LFM3 template's tool_call syntax with raw llama.cpp GBNF."""
import argparse
import asyncio
import json
from pathlib import Path
import re
from unittest.mock import patch

import run_native as runner
from run import bench, tb
from native_screen import Dispatch
from harness_v2.devices import MAX_STEPS
from parallel import Rejected, require

ORDER = ('E6G-CN','E6G-EN')
OPEN = '<tool_call>\n<function=dispatch>\n'
CLOSE = '</function>\n</tool_call>'
UNKNOWN = '<tool_call>\n<function=UNKNOWN>\n'+CLOSE
END = '\n</parameter>\n'
PARAM = re.compile(r'<parameter=([a-z_]+)>\n([^\n<>]+)\n</parameter>\n')


def literal(text):
    return json.dumps(text, ensure_ascii=False)


def alternatives(values):
    return '('+' | '.join(literal(s) for s in values)+')'


class Constrained(Dispatch):
    def grammar(self):
        # Every field order follows the existing schema. No user text, answer key,
        # route choice, battery, inventory assignment or device preference here.
        def field(key, rule):
            return ' '.join((literal('<parameter='+key+'>\n'),rule,literal(END)))

        reverse = {label:code for code,label in self.sites.items()}
        agents = field('agent_id',alternatives(self.labels))
        actions = []
        for name,schema in self.schemas.items():
            if name == 'UNKNOWN':
                continue
            parts = [field('action',literal(name))]
            for key,spec in schema['properties'].items():
                if key == 'agent_id':
                    continue
                if key == 'sites':
                    point = alternatives(literal(reverse[x]) for x in spec['items']['enum'])
                    value = (literal('[')+' '+point+' ('+literal(', ')+' '+point+
                             '){0,'+str(spec['maxItems']-1)+'} '+literal(']'))
                elif key == 'cargo_id':
                    value = alternatives(spec['enum'])
                else:
                    value = alternatives(reverse[x] for x in spec['enum'])
                parts.append(field(key,value))
            actions.append(' '.join(parts))
        limit = len(self.links)*MAX_STEPS
        return ('root ::= '+literal(UNKNOWN)+' | call ('+literal('\n\n')+' call){0,'+str(limit-1)+'}\n'
                'call ::= '+literal(OPEN)+' '+agents+' action '+literal(CLOSE)+'\n'
                'action ::= '+' | '.join(actions)+'\n')

    def packet(self,text):
        p = super().packet(text)
        # The visible tool declarations were already inserted by Dispatch.
        # Chat-completions' own auto grammar must not compete with the explicit one.
        del p['tools'], p['tool_choice']
        p['grammar'] = self.grammar()
        return p

    def parse_call(self,raw):
        if raw == UNKNOWN:
            return dict(name='UNKNOWN', arguments='{}')
        require(raw.startswith(OPEN) and raw.endswith(CLOSE),'工具包装不完整')
        body = raw[len(OPEN):-len(CLOSE)]
        args = {}
        pos = 0
        while pos < len(body):
            match = PARAM.match(body,pos)
            require(match is not None,'参数格式错误')
            key,value = match.groups()
            require(key not in args,'参数重复')
            if key == 'sites':
                try:
                    parsed = json.loads(value)
                except (ValueError,RecursionError) as exc:
                    raise Rejected('地标列表错误') from exc
                require(isinstance(parsed,list) and literal(parsed)==value,'地标数组格式错误')
                value = parsed
            args[key] = value
            pos = match.end()
        action = args.get('action')
        require(action in self.schemas and action != 'UNKNOWN','动作不存在')
        fields = self.schemas[action]['properties']
        require(list(args) == ['agent_id','action',*(k for k in fields if k!='agent_id')],'参数与动作不匹配')
        return dict(name='dispatch', arguments=literal(args))

    def decode(self,choice):
        msg = choice['message']
        raw = msg.get('content')
        require(choice.get('finish_reason')=='stop' and not msg.get('tool_calls')
                and not msg.get('reasoning_content') and isinstance(raw,str) and 0<len(raw)<=16384,
                '未正常结束或正文不完整')
        calls = [dict(type='function',function=self.parse_call(s)) for s in raw.split('\n\n')]
        return super().decode(dict(finish_reason='tool_calls',message=dict(content='',tool_calls=calls)))


def prepare(case,name):
    if name not in ORDER:
        raise ValueError(name)
    codec = Constrained(tb.scene(case),name=='E6G-EN')
    return codec,codec.packet(case['text'])


def verify_source(folder, replay=True):
    file = folder/'grammar.json'
    data = {'dispatch_grammar.py':bench.digest(Path(__file__))}
    if file.exists() or replay:
        if json.loads(file.read_text()) != data:
            raise ValueError('受限解码实现已变更')
    else:
        folder.mkdir(exist_ok=True,parents=True)
        file.write_text(json.dumps(data,indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime',type=Path,default=bench.RUNTIME)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--variants',nargs='+',choices=ORDER,default=ORDER)
    parser.add_argument('--full',action='store_true')
    parser.add_argument('--replay',action='store_true')
    args = parser.parse_args()
    verify_source(args.out,args.replay)
    with patch.object(runner.ns,'prepare',prepare):
        asyncio.run(runner.main(args))
