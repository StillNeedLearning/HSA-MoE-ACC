"""Input-only variants. All four use E7's original seven skills and refusal."""
import json

import ablation
import e7
import signature_json
from run import tb
from harness_v2.native import DESCRIPTIONS

ORDER = ('E8-A', 'E8-B', 'E8-C', 'E8-M')


def common_values(schemas):
    fields = schemas['deliver']['properties']
    places = schemas['navigate']['properties']['sites']['items']['enum']
    return '\n'.join(('agent_id=' + ','.join(fields['agent_id']['enum']),
                      'cargo_id=' + ','.join(fields['cargo_id']['enum']),
                      '地标=' + ','.join(places)))


def medium_view(schemas):
    """Keep per-tool device choices, description, required fields and types.
    Cargo IDs and places are already listed once in common_values.
    """
    for name, schema in schemas.items():
        properties = {}
        for key, field in schema['properties'].items():
            if key == 'agent_id':
                properties[key] = field
            elif key == 'sites':
                properties[key] = dict(type='array', items=dict(type='string'))
            else:
                properties[key] = dict(type='string')
        fn = dict(name=name, description=DESCRIPTIONS[name],
                  parameters=dict(type='object', properties=properties, required=schema['required']))
        yield json.dumps(fn, ensure_ascii=False, separators=(',', ':'))


def prepare(case, variant):
    if variant not in ORDER:
        raise ValueError(variant)
    codec = e7.StrictCatalog(tb.scene(case))
    if variant == 'E8-B':
        _, packet = signature_json.prepare(case, 'E2J')
    else:
        _, packet = ablation.prepare(case, 'E2')
    del packet['tools'], packet['tool_choice']
    packet['grammar'] = codec.grammar()
    if variant in ('E8-C', 'E8-M'):
        system = packet['messages'][0]
        prefix, tools = system['content'].split('\n\n<tools>\n')
        if variant == 'E8-M':
            tools = '\n'.join(medium_view(codec.schemas)) + '\n</tools>'
        system['content'] = prefix + '\n' + common_values(codec.schemas) + '\n\n<tools>\n' + tools
    return codec, packet
