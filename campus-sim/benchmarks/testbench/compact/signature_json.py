"""Follow-up to E2. Render exactly the same tool names and argument labels as JSON."""
import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ablation as a

prepare_e = a.prepare


def prepare(case, variant):
    if variant != 'E2J':
        raise ValueError(variant)
    codec, packet = prepare_e(case, 'E2')
    system = packet['messages'][0]
    head, signatures = system['content'].split('\n\n<tools>\n')
    lines = []
    for sig in signatures.removesuffix('\n</tools>').splitlines():
        name, params = sig.removesuffix(')').split('(')
        lines.append(json.dumps(dict(name=name, parameters=params.split(',') if params else []),
                                separators=(',',':')))
    system['content'] = head+'\n\n<tools>\n'+'\n'.join(lines)+'\n</tools>'
    return codec, packet


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, default=a.bench.RUNTIME)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--replay', action='store_true')
    args = parser.parse_args()
    config = args.out/'signature.json'
    meta = dict(source=a.bench.digest(Path(__file__)), variant='E2J',
                parent=a.bench.digest(Path(a.__file__)))
    if args.out.exists() or args.replay:
        if json.loads(config.read_text()) != meta:
            raise ValueError('Unexpected E2J run')
    else:
        args.out.mkdir(parents=True)
        config.write_text(json.dumps(meta, indent=2)+'\n')
    scope = SimpleNamespace(**(vars(a.run.compact) | {'VARIANTS': ('E2J',)}))
    with patch.object(a.run, 'prepare', prepare), patch.object(a.run, 'evaluate', a.evaluate), \
            patch.object(a.run, 'compact', scope):
        asyncio.run(a.run.main(args))
