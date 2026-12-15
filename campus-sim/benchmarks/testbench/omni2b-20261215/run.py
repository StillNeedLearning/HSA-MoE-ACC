"""Compare the archived interfaces on the frozen TB-240, separate local llama.cpp processes."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE.parents[1] / 'omni-2b-20261214'
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT/'tools'), str(ARCHIVE)]
import bench_common as bench
import testbench as runner
from candidate import Candidate
from harness_v2 import inference
from harness_v2.native import Catalog

SUITE = '99019641425963436142d99a129d11e02ea41a3e60db92313e442316f32b890d'
VERSIONS = {'v2': Catalog, 'candidate': Candidate}


async def compare(runtime, out):
    tb = runner.tb
    if tb.digest(json.loads((tb.ROOT/'freeze.json').read_text())) != SUITE:
        raise ValueError('Unexpected testbench')
    cases = tb.verify()
    prior = json.loads((ARCHIVE/'settings.json').read_text())
    bench.SERVER = runtime/'llama-b12977/llama-server'
    bench.WEIGHTS = runtime/bench.WEIGHTS.name
    paths = [ARCHIVE/'candidate.py', ROOT/'tools/harness_v2/native.py', ROOT/'tools/harness_v2/inference.py',
             ROOT/'tools/testbench.py', HERE/'run.py']
    hashes = {p.name: bench.digest(p) for p in paths}
    weights = bench.digest(bench.WEIGHTS)
    if (hashes['candidate.py'] != prior['candidate'] or weights != prior['weights']
            or hashes['native.py'] != '1096d9346b5d3f7509a7799086f78ac51cab32403d061987c0dfdeb72f054dde'
            or bench.FLAGS != prior['flags']):
        raise ValueError('Unexpected interface, weights or flags')
    out.mkdir(parents=True, exist_ok=True)
    meta = dict(suite=SUITE, sha256=hashes, weights=weights, server=bench.digest(bench.SERVER),
                flags=bench.FLAGS, order='TB-001..TB-240', warmup=False)
    config = out/'settings.json'
    if config.exists() and json.loads(config.read_text()) != meta:
        raise ValueError('Run settings changed')
    config.write_text(json.dumps(meta, indent=2)+'\n')
    for name, interface in VERSIONS.items():
        target = out/(name+'.jsonl')
        if target.exists() and len(target.read_text().splitlines()) == len(cases):
            raise FileExistsError(target)
        print('START', name, flush=True)
        start = time.monotonic()
        with patch.object(inference, 'Catalog', interface):
            async with bench.isolated_server():
                await runner.run(argparse.Namespace(command='lfm3',path=target),cases)
        print('FINISHED', name, round(time.monotonic()-start,2),flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', type=Path, default=bench.RUNTIME)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(compare(args.runtime.resolve(), args.out.resolve()))
