"""B-neutral, the short TB-240 comparison with the original XML grammar."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / 'tools'), str(HERE.parent)]
from harness_v2.carrier import (XmlCatalog, CLOSE, UNKNOWN, END, literal, cargo_context,
                                cargo_prefix, readiness, llama_packet)
from harness_v2.devices import MAX_STEPS


def alternatives(values):
    return '(' + ' | '.join(literal(s) for s in values) + ')'


class Candidate(XmlCatalog):
    def __init__(self, view, variant='B-neutral'):
        if variant != 'B-neutral':
            raise ValueError(variant)
        super().__init__(view)
        prefix = cargo_prefix(self.system, self.schemas, self.devices)
        self.prompt = prefix + '\n' + self.state + readiness(view, self.devices, variant)

    def _context(self, view, names):
        return cargo_context(view, names, False)

    def messages(self, text):
        return [dict(role='system', content=self.prompt), dict(role='user', content='用户指令：' + text)]

    def packet(self, text):
        return llama_packet(self.messages(text), 256, self.grammar())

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
