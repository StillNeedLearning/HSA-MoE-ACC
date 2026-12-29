"""Prepare local XSim dependencies from the repository's pinned OpenTPU tree."""
from pathlib import Path
import argparse
import random
import shutil
import sys

LAB = Path(__file__).resolve().parent
sys.path.insert(0, str(LAB / 'stream'))
from depth import fifo_source
from provenance import UP, COPIES, mxu_text, rows


def prepare():
    for name in COPIES:
        src = UP / name
        dst = LAB / 'rtl' / src.name
        if src.name == 'otpu_mxu.sv':
            dst.write_text(mxu_text(src.read_text(encoding='utf-8'), generate=True),
                           encoding='utf-8', newline='\n')
        else:
            shutil.copyfile(src, dst)
    shutil.copyfile(UP.parent / 'LICENSE', LAB / 'rtl/LICENSE')
    fifo = LAB / 'results/depth/k1/fifo4k.sv'
    fifo.parent.mkdir(parents=True, exist_ok=True)
    fifo.write_text(fifo_source(6), encoding='ascii', newline='\n')
    (LAB / 'data').mkdir(exist_ok=True)
    checked = list(rows())
    assert len(checked) == 12
    print('Checked 12 upstream sources and prepared the 1 KiB FIFO.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--smoke', action='store_true', help='Create synthetic V input for unit.py only')
    args = parser.parse_args()
    prepare()
    if args.smoke:
        target = LAB / 'data/incoming.hex'
        rng = random.Random(314159)
        data = ''.join(f'{rng.getrandbits(128):032x}\n' for _ in range(513 * 32))
        if target.exists() and target.read_text(encoding='ascii') != data:
            parser.error('Existing V input differs. Run prepare.py without --smoke to keep it.')
        target.write_text(data, encoding='ascii', newline='\n')
