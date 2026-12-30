"""Standalone OpenTPU W8/WG1 numerical oracle. No ISA simulator imports.

All byte arrays are little endian. ACT code and weight code shape [row, KB,128].
Scale rows are raw RSC/W8 bytes. UNIT uses shape [N,0].
"""
import numpy as np

UNIT, ACC, RMAX, ASCALE, RSC = 1, 2, 4, 8, 128


def _flush(x, arithmetic=False):
    """Signed FTZ, canonical arithmetic NaN. Keep existing NaN bits for compares."""
    bits = np.asarray(x, '<f4').view('<u4').copy()
    magnitude = bits & 0x7fffffff
    np.bitwise_and(bits, np.uint32(0x80000000), out=bits, where=magnitude < 0x800000)
    if arithmetic:
        np.copyto(bits, np.uint32(0x7fc00000), where=magnitude > 0x7f800000)
    return bits.view('<f4')


def _op(op, x, y):
    with np.errstate(all='ignore'):
        return _flush(op(_flush(x), _flush(y), dtype=np.float32), arithmetic=True)


def evaluate(*, x, sa, da, weight, scales, old, alpha, k0, ab, flags, ors, rs):
    """Return integer accumulator, FP32 result and optional per-row maximum."""
    m, kb, d = x.shape
    n = len(weight)
    if d != 128 or not 0 < m <= 16 or not n or not kb or ab < 0 or ab + kb > 128:
        raise ValueError("invalid ACT shape")
    if flags & ~0x8f or (flags & ASCALE and flags & 3 != 3):
        raise ValueError("unsupported W8 flags")
    if flags & (ASCALE | RMAX) and m > 4:
        raise ValueError("epilogue needs M<=4")
    if not 0 <= k0 <= 255 or rs % 128 or rs < kb*128 or ors < n:
        raise ValueError("invalid stride or k0")
    if (weight.shape != (n, kb, d) or old.shape != (m, n) or alpha.shape != (m,)
            or da.shape != (m, kb, 4) or sa.shape != (m, kb) or len(scales) != n):
        raise ValueError("inconsistent input shapes")
    if not (sa.view('u4') == sa[:, :1].view('u4')).all():
        raise ValueError("Sa must remain constant across each ACT row")

    sw = np.ones(n, '<f4')
    dw = np.zeros((n, kb), np.int64)
    if not flags & UNIT:
        stride = scales.shape[1]
        if stride % 4 or stride < (4 if flags & RSC else 4+k0+kb):
            raise ValueError("scale row too short or misaligned")
        sw = scales[:, :4].copy().view('<f4').reshape(n)
        if not flags & RSC:
            dw[:] = scales[:, 4+k0:4+k0+kb]

    # Independent integer reference: fixed-width signed operands, 32 products per da.
    # Each 32-term group joins two D/8 groups sharing the same W8 offsets.
    acc = np.zeros((m, n), np.int64)
    for k in range(kb):
        for group in range(4):
            part = slice(32*group, 32*(group+1))
            a = x[:, k, part].view('i1').astype(np.int64)
            b = weight[:, k, part].view('i1').astype(np.int64)
            shift = 16 - dw[:, k] - da[:, k, group, None].astype(np.int64)
            acc += np.where(shift < 0, 0, (a @ b.T) << np.maximum(shift, 0))
    if np.any((acc >= (1 << 47)) | (acc < -(1 << 47))):
        raise OverflowError("outside 48-bit signed domain")
    f = _op(np.multiply, acc.astype('<f4'), sw)
    y = _op(np.multiply, f, _op(np.multiply, sa[:, :1], 2.0**-16))
    if flags & ACC:
        before = _op(np.multiply, old, alpha[:, None]) if flags & ASCALE else old
        y = _op(np.add, before, y)
    maxima = np.zeros(m, '<f4')
    if flags & RMAX:
        raw = _flush(y).view('<u4')
        key = np.where(raw >> 31, ~raw, raw ^ np.uint32(0x80000000))
        maxima = raw[np.arange(m), key.argmax(axis=1)].view('<f4')
    return acc, y, maxima
