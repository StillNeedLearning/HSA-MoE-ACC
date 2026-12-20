"""E7. Force the existing LFM3 tool format while keeping V2's visible prompt."""
import json
from run import tb
from harness_v2.native import Catalog
from harness_v2.devices import MAX_STEPS
from harness_v2.carrier import XmlCatalog, CLOSE, UNKNOWN, END, literal
from dispatch_grammar import alternatives


class StrictCatalog(XmlCatalog):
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


def prepare(case, variant):
    codec = {'V2': Catalog, 'E7': StrictCatalog}[variant](tb.scene(case))
    return codec, codec.packet(case['text'])
