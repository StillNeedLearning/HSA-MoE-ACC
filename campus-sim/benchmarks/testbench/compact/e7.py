"""E7. Force the existing LFM3 tool format while keeping V2's visible prompt."""
import json
import re

from run import tb
from harness_v2.native import Catalog
from harness_v2.devices import MAX_STEPS
from parallel import Rejected, require
from dispatch_grammar import literal, alternatives, CLOSE, PARAM, UNKNOWN, END

HEADER = re.compile(r'<tool_call>\n<function=([a-z_]+)>\n')


class StrictCatalog(Catalog):
    def grammar(self):
        # Only constrain what each V2 tool advertises. Do not derive a plan
        # from a request, exclude low batteries, or silently select a payload.
        tools = []
        for name, schema in self.schemas.items():
            if name == 'UNKNOWN':
                continue
            parts = [literal('<tool_call>\n<function='+name+'>\n')]
            for key, field in schema['properties'].items():
                if key == 'sites':
                    point = alternatives(literal(x) for x in field['items']['enum'])
                    assert field['minItems'] == 1
                    expr = (literal('[')+' '+point+' ('+literal(', ')+' '+point+
                            '){0,'+str(field['maxItems']-1)+'} '+literal(']'))
                else:
                    expr = alternatives(field['enum'])
                parts.extend([literal('<parameter='+key+'>\n'), expr, literal(END)])
            tools.append(' '.join([*parts, literal(CLOSE)]))
        # Catalog accepts either refusal. Only the refusal branch may emit plain text.
        return ('root ::= "UNKNOWN" | '+literal(UNKNOWN)+' | call ('+literal('\n\n')+
                ' call){0,'+str(len(self.links)*MAX_STEPS-1)+'}\ncall ::= '+' | '.join(tools)+'\n')

    def packet(self, text):
        p = super().packet(text)
        # Explicit GBNF and llama.cpp's auto tool parser are mutually exclusive.
        # Reinsert the original template block verbatim and check /apply-template.
        lines = [json.dumps(t['function'], ensure_ascii=False) for t in p.pop('tools')]
        del p['tool_choice']
        p['messages'][0]['content'] += '\n\n<tools>\n'+'\n'.join(lines)+'\n</tools>'
        p['grammar'] = self.grammar()
        return p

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


def prepare(case, variant):
    codec = {'V2': Catalog, 'E7': StrictCatalog}[variant](tb.scene(case))
    return codec, codec.packet(case['text'])
