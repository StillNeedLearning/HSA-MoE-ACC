"""Single-factor follow-up. Move stock and device state across the user-role boundary."""
import argparse
import asyncio
from pathlib import Path
import json
from unittest.mock import patch

import run

original = run.compact.Compact


class Separate(original):
    def messages(self, text):
        return [dict(role='system', content=self.system+'\n'+self.state),
                dict(role='user', content='用户指令：'+text)]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, default=run.bench.RUNTIME)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--replay', action='store_true')
    args = parser.parse_args()
    config = args.out / 'diagnostic.json'
    meta = dict(change='state-to-system', variant='BB', source=run.bench.digest(Path(__file__)))
    if config.exists() or args.replay:
        if json.loads(config.read_text()) != meta:
            raise ValueError('Diagnostic settings differ')
    else:
        args.out.mkdir(exist_ok=False, parents=True)
        config.write_text(json.dumps(meta, indent=2)+'\n')
    with patch.object(run.compact, 'Compact', Separate), patch.object(run.compact, 'VARIANTS', ('BB',)):
        asyncio.run(run.main(args))
