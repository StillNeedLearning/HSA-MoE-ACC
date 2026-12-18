"""Single-factor experiments. Use the same native contracts and frozen compact scorer."""
import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import run
from run import bench, tb
from harness_v2 import native
from harness_v2.compact import xy
from operations import fits_payload
from parallel import Rejected

ORDER = ('E1','E2','E3','E4')
prepare_ab = run.prepare
evaluate_ab = run.evaluate


class Lean(native.Catalog):
    @staticmethod
    def _context(view, names):
        # Same rules, names, coordinates, threshold and loading semantics as Catalog.
        places = ' '.join(native.PLACES[k]+xy(p) for k,p in native.SITES.items() if k!='BASE')
        fixed = [native.SYSTEM, '地标(东,北)：'+places]
        stock = []
        for item in view.cargo:
            at = native.PLACES[item['site']] if item['site'] else names.get(item['carrier'], item['carrier'])
            stock.append(f"{item['id']}={item['label']}{item['kg']}kg@{at}")
        state = [' '.join(stock)]
        for uid, name in names.items():
            p, d = view.links[uid][2], view.states[uid]
            bound = '<' if p['payload_limit_exclusive'] else '≤'
            fixed.append(f"{name}{bound}{p['max_payload_kg']}kg 基地{xy(p.get('home_m',[0,0]))}")
            ids = [i['id'] for i in view.cargo if i['site'] and not i['carrier']
                   and not d['payload_kg'] and fits_payload(p, i['kg'])]
            state.append(f"{name} {view.available(uid)}{round(d['sim_battery_pct'])}%"
                         f"@{xy(d['position_m'])} 可装={','.join(ids) or '无'}")
        return '\n'.join(fixed), '\n'.join(state)


def prepare(case, variant):
    if variant == 'E3':
        codec, packet = prepare_ab(case, 'AB')
        del packet['grammar']
        return codec, packet
    if variant not in ORDER:
        raise ValueError(variant)
    codec = Lean(tb.scene(case))
    packet = codec.packet(case['text'])
    if variant in ('E2','E4'):
        # The GGUF template respects defer_loading. Keep full schemas at the API.
        signatures = []
        for tool in packet['tools']:
            fn = tool['function']
            fn['defer_loading'] = True
            names = [key + ('[]' if field.get('type')=='array' else '')
                     for key,field in fn['parameters']['properties'].items()]
            signatures.append(fn['name']+'('+','.join(names)+')')
        packet['messages'][0]['content'] += '\n\n<tools>\n'+'\n'.join(signatures)+'\n</tools>'
        if variant == 'E4':
            packet['tool_choice'] = 'required'
    return codec, packet


def evaluate(case, codec, choices):
    if not isinstance(codec, Lean):
        return evaluate_ab(case, codec, choices)
    choice, = choices
    try:
        decision = codec.decode(choice)
    except (Rejected, KeyError, ValueError, TypeError, AttributeError, RecursionError):
        decision = None
    return decision, tb.grade(case, decision)


async def main(args):
    native_path = Path(native.__file__)
    expected = json.loads((tb.ROOT/'omni2b-20261215/settings.json').read_text())
    if bench.digest(native_path) != expected['sha256']['native.py']:
        raise ValueError('原生调用实现已变更')
    meta = dict(ablation=bench.digest(Path(__file__)), native=bench.digest(native_path),
                run=bench.digest(Path(run.__file__)), compact=bench.digest(Path(run.compact.__file__)))
    path = args.out/'ablation.json'
    if path.exists() or args.replay:
        if json.loads(path.read_text()) != meta:
            raise ValueError('实验配置不匹配')
    else:
        args.out.mkdir(parents=True, exist_ok=False)
        path.write_text(json.dumps(meta, indent=2)+'\n')
    # Keep Compact's AA/AB/BA/BB validation independent of the runner's E1..E4 order.
    scope = SimpleNamespace(**(vars(run.compact) | {'VARIANTS': ORDER}))
    with patch.object(run, 'prepare', prepare), patch.object(run, 'evaluate', evaluate), \
            patch.object(run, 'compact', scope):
        await run.main(args)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, default=bench.RUNTIME)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--replay', action='store_true')
    asyncio.run(main(parser.parse_args()))
