"""Capture first actual W8 MM of each projection at the selected LFM3 position.

Use a disposable, ignored output directory. No model or fixture is committed.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "third_party/opentpu"))
from opentpu import isa
from opentpu.isasim import Slice


def extract(s, ins, keep):
    """Capture entire K and M, but at most keep output columns from a real MM."""
    a, b, c, nk, rs, mo, srs = ins.w
    sa = s.da(ins.ra, a)
    ssa = s.da(ins.rb, b)
    out = s.ta(ins.rc, c)
    n, kb, k0 = min(keep, nk & 65535), nk >> 16 & 255, nk >> 24
    m, ab, ors = mo >> 16 & 255, mo >> 24, mo & 65535
    flags = ins.flags
    assert (flags & 0x70) == 0 and not ins.rd and not srs & isa.MM_SPL
    idx = out + np.arange(m)[:, None] * ors + np.arange(n)
    scales = np.zeros((n, 0 if flags & isa.F_UNIT else srs), np.uint8)
    codes = np.empty((n, kb, 128), np.int8)
    for row in range(n):
        code = sa + rs * row
        scale = ssa + srs * row
        codes[row] = s.dram[code:code + kb*128].view('i1').reshape(kb, 128)
        if scales.size:
            scales[row] = s.dram[scale:scale + srs]
    alpha = np.zeros(m, 'f4')
    if flags & isa.F_ASCALE:
        alpha[:] = s.tget(s.ta(ins.rb, b) + np.arange(m))
    old = s.tget(idx).copy() if flags & isa.F_ACC else np.zeros((m, n), 'f4')
    sl = (slice(0, m), slice(ab, ab + kb))
    arrays = dict(x=s.act[:m, ab*128:(ab+kb)*128].reshape(m, kb, 128).copy(),
                  sa=s.ascale[sl].copy(), da=s.adoff[sl].copy(),
                  weight=codes, scales=scales, old=old, alpha=alpha)
    meta = dict(k0=k0, ab=ab, flags=flags, ors=n, rs=rs)
    return arrays, meta, idx, dict(code=sa, scale_or_alpha=ssa, out=out, ors=ors, n=nk & 65535)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('adapter', 'model', 'data', 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    parser.add_argument('--pos', type=int, default=16)
    parser.add_argument('--columns', type=int, default=5)
    parser.add_argument('--whole', action='store_true',
                        help='preserve every column and distinguish ACC and final vocabulary tile')
    args = parser.parse_args()
    if args.pos not in (0, 15, 16) or not 1 <= args.columns <= 32:
        parser.error('pos=0/15/16, columns=1..32')
    sys.path.insert(0, str(args.adapter.resolve()))
    from isa_text import TextImage, TextWeights, board_config, qwen3
    record = json.loads((args.adapter / 'reduced_isa_comparison.json').read_text())
    trace = json.loads((args.data / f'p{args.pos}-reduced.json').read_text())
    cfg = board_config(**record['configs']['reduced'])
    model = json.loads((args.model / 'config.json').read_text())['text_config']
    image = TextImage(model, cfg, 24, 'int8')
    weights = TextWeights(args.model)
    sha = hashlib.sha256()
    with (args.model / 'model.safetensors').open('rb') as src:
        for chunk in iter(lambda: src.read(1 << 23), b''):
            sha.update(chunk)
    print('model', sha.hexdigest(), 'packing', flush=True)
    backend = qwen3.IsaBackend(cfg, image.build(weights), adopt=True)
    args.output.mkdir(exist_ok=True, parents=True)
    kept = {}
    original = Slice._mm

    def capture(s, ins):
        row = trace['static'][s.pc]
        kind = row['kind']
        if args.whole and kind == 'down' and (ins.flags & isa.F_ACC):
            kind = 'downAcc'
        if args.whole and kind == 'lmHead' and (ins.w[3] & 65535) == 5120:
            kind = 'headTail'
        if kind in kept:
            return original(s, ins)
        assert row['op'] == 'MM' and row['words'] == ins.encode()
        arrays, meta, idx, origin = extract(s, ins, 65535 if args.whole else args.columns)
        original(s, ins)
        np.savez(args.output / (kind + '.npz'), **arrays, **meta, isa_y=s.tget(idx))
        kept[kind] = dict(pc=s.pc, layer=row['layer'], words=row['words'],
                          original=origin, cropped=meta, shape=list(idx.shape))
        print(kind, kept[kind], flush=True)

    for pos in range(args.pos + 1):
        item = record['steps'][pos]
        image.inputs(backend, weights, item['input_token'], pos)
        prog = image.compile(pos, item['need_logits'])
        assert hashlib.sha256(isa.assemble(prog[0])).hexdigest() == item['reduced']['program_sha256']
        if pos == args.pos:
            with patch.object(Slice, '_mm', capture):
                backend.run(prog)
        else:
            backend.run(prog)
        if item['need_logits']:
            scores = backend.read(0, image.io['logits'], 128000 * 4)
            assert hashlib.sha256(scores).hexdigest() == item['logits_sha256']
        print('passed', pos, flush=True)
    obj = dict(source_sha256=sha.hexdigest(), pos=args.pos, layers=24, whole=args.whole, samples=kept)
    (args.output / 'origin.json').write_text(json.dumps(obj, indent=2) + '\n')


if __name__ == '__main__':
    main()
