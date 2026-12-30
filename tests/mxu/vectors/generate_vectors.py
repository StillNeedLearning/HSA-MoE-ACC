"""Generate deterministic small TB fixtures after comparison with the fixed ISA."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / 'model'), str(HERE.parents[2] / 'third_party/opentpu')]
from mxu_golden import evaluate, UNIT, ACC, ASCALE, RMAX, RSC
from opentpu import isa
from opentpu.isasim import Slice, board_config


def synthetic(rng, m, n, kb, flags, k0, ab, pad):
    def codes(rows):
        return rng.integers(-127, 128, (rows, kb, 128), dtype=np.int8)
    def fp(shape):
        return rng.uniform(.001, .05, shape).astype('<f4')
    srs = 0 if flags & UNIT else 4 if flags & RSC else 4 + ((k0+kb+3)//4)*4
    scales = np.zeros((n, srs), 'u1')
    if srs:
        scales[:, :4] = fp(n).view('u1').reshape(n, 4)
        if srs > 4:
            scales[:, 4:] = rng.integers(0, 13, (n, srs-4))
    return dict(x=codes(m), sa=np.repeat(fp((m, 1)), kb, axis=1),
                da=rng.integers(0, 13, (m, kb, 4), dtype=np.uint8),
                weight=codes(n), scales=scales, old=rng.standard_normal((m, n)).astype('<f4'),
                alpha=fp(m), k0=k0, ab=ab, flags=flags, ors=n+pad, rs=kb*128)


def check(v, dest=None):
    acc, y, maxima = evaluate(**v)
    m, n = y.shape
    kb = v['x'].shape[1]
    k0, ab, flags, ors, rs = [v[k] for k in ('k0', 'ab', 'flags', 'ors', 'rs')]
    srs = v['scales'].shape[1]
    sa, out, scale = 0, 128, 32
    ssa = max(1 << 19, n*rs)
    dram_size = 1 << max(20, (ssa+n*srs-1).bit_length())
    ins = isa.mm(sa, ssa, out, n, kb, rs, ors, m, ab, srs,
                 unit=bool(flags & UNIT), acc=bool(flags & ACC), rmax=bool(flags & RMAX),
                 ascale=scale if flags & ASCALE else None, k0=k0, rsc=bool(flags & RSC))
    cfg = board_config(DRAM_BYTES=dram_size, TMEM_WORDS=32768, ACT_ROWS=16, MCOLS=4,
                       SEQ_WC=False, PAIR=False, OUTER=False, DSTEP=False, WG=1)
    s = Slice(cfg, 0, [ins], None)
    s.act[:m, ab*128:(ab+kb)*128] = v['x'].reshape(m, -1)
    s.ascale[:m, ab:ab+kb] = v['sa']
    s.adoff[:m, ab:ab+kb] = v['da']
    for i, row in enumerate(v['weight']):
        s.dram[sa+i*rs:sa+i*rs+kb*128] = row.view('u1').reshape(-1)
    s.dram[ssa:ssa+n*srs] = v['scales'].reshape(-1)
    idx = out + np.arange(m)[:, None]*ors + np.arange(n)
    s.tmem[idx] = v['old'].view('<u4')
    s.tmem[scale:scale+m] = v['alpha'].view('<u4')
    expected = s.tmem.copy()
    expected[idx] = y.view('<u4')
    if flags & RMAX:
        expected[out+m*ors:out+m*ors+m] = maxima.view('<u4')
    s.step()
    np.testing.assert_array_equal(s.tmem, expected)
    if dest:
        lines = [f'{z:x}' for z in (m, n, kb, k0, ab, flags, ors, rs, srs)]
        def emit(data, width):
            raw = data.tobytes(order='C')
            for j in range(0, len(raw), width):
                lines.append(raw[j:j+width].ljust(width, b'\0')[::-1].hex())
        emit(v['x'], 128)
        pair = np.concatenate([v['sa'].view('u1').reshape(m, kb, 4), v['da']], axis=2)
        emit(pair, 8)
        emit(v['weight'], 128)
        emit(v['scales'], 32)
        for data in (v['old'], v['alpha'], y, maxima):
            emit(data, 4)
        dest.write_text('\n'.join(lines) + '\n', encoding='ascii')
        print(dest.name, 'M/N/KB', m, n, kb, 'flags', hex(flags), 'acc00', acc[0, 0])
    return y


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=HERE/'fixtures')
    parser.add_argument('--capture', type=Path)
    parser.add_argument('--random', type=int, default=100)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    rng = np.random.default_rng(1225)
    for name, shape in [('acc', (2, 7, 3, ACC|RMAX, 1, 2, 4)),
                        ('ascale', (4, 5, 2, UNIT|ACC|ASCALE, 0, 1, 2)),
                        ('rsc', (4, 5, 1, RSC|RMAX, 0, 0, 0))]:
        check(synthetic(rng, *shape), args.output / f'w8_{name}.memh')
    for i in range(args.random):
        flags = (0, ACC, RMAX, ACC|RMAX, RSC|RMAX, UNIT, UNIT|ACC|ASCALE)[i % 7]
        m = (1, 2, 4)[i % 3] if flags & (ASCALE|RMAX) else (1, 2, 4, 5, 16)[i % 5]
        check(synthetic(rng, m, i%17+1, i%16+1, flags, i%9, i%11, i%5))
    print(f'PASS synthetic ISA: {3 + args.random}')
    if args.capture:
        meta = json.loads((args.capture / 'origin.json').read_text())
        for key in meta['samples']:
            with np.load(args.capture / (key + '.npz')) as data:
                v = {k: int(data[k]) if not data[k].ndim else data[k] for k in data.files}
            ref = v.pop('isa_y')
            name = 'head' if key == 'lmHead' else key
            y = check(v, args.output / f'real_{name}.memh')
            np.testing.assert_array_equal(y.view('u4'), ref.view('u4'))
        print('PASS captured ISA:', len(meta['samples']))


if __name__ == '__main__':
    main()
