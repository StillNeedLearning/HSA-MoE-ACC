"""Build a 32K-word B program, its initial image, per-write trace and ACT contents."""
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "third_party/opentpu"))
from opentpu import Config, isa as I
from opentpu.isasim import Machine


def build():
    # Distinct inputs, including negative weights and a repeated router maximum.
    rng = np.random.default_rng(623)
    init = rng.uniform(-2, 2, 6144).astype(np.float32)
    init[4352:4608] = -np.abs(init[4352:4608]) - 1
    init[4352 + np.array([5, 10, 255])] = -0.5
    init[4608:5376] *= np.repeat(np.exp2(-np.arange(24) % 6 - 5), 32)
    program = []

    def op(fn, dst, a, n, b=0, mode=I.B_FULL, imm=0):
        program.append(I.vop(fn, dst, a, b, 1, n, 0, 0, 0, mode, imm))

    # RMSNorm. Read the old scalar/data before overwriting it in place.
    op(I.V_RSSQ, 8192, 0, 2048)
    op(I.V_MUL, 8192, 8192, 1, mode=I.B_SCALAR, imm=1/2048)
    op(I.V_ADD, 8192, 8192, 1, mode=I.B_SCALAR, imm=1e-5)
    op(I.V_RSQRT, 8192, 8192, 1)
    op(I.V_MUL, 11264, 0, 2048, 8192, I.B_ROW)
    op(I.V_MUL, 2048, 11264, 2048, 2048)
    # PC46-style residual update: preserve the original x until the ADD.
    op(I.V_ADD, 0, 0, 2048, 2048)
    # Stable Softmax: convert to base 2, subtract row maximum, normalize.
    op(I.V_MUL, 9000, 4096, 65, mode=I.B_SCALAR, imm=np.log2(np.e))
    op(I.V_RMAX, 9100, 9000, 65)
    op(I.V_EXP2SUB, 9000, 9000, 65, 9100, I.B_ROW)
    op(I.V_RSUM, 9101, 9000, 65)
    op(I.V_RECIP, 9101, 9101, 1)
    op(I.V_MUL, 9000, 9000, 65, 9101, I.B_ROW)
    program.append(I.argmax(9200, 4352, 1, 256, base=100))
    # PC57..63: SiLU(gate) * up, then QACT. Retain the FP32 TMEM handoff.
    op(I.V_MUL, 14000, 4608, 768, mode=I.B_SCALAR, imm=-np.log2(np.e))
    op(I.V_EXP2, 14000, 14000, 768)
    op(I.V_ADD, 14000, 14000, 768, mode=I.B_SCALAR, imm=1.)
    op(I.V_RECIP, 14000, 14000, 768)
    op(I.V_MUL, 4608, 4608, 768, 14000)
    op(I.V_MUL, 10000, 4608, 768, 5376)
    program += [I.qact(10000, 1, 0, 6, 768), I.halt()]
    assert len(program) == 22
    model = Machine(Config(S=1, D=128), [program], [None]).slices[0]
    model.tput(np.arange(init.size), init)
    with open("imem.hex", "w", encoding="ascii") as im, open("writes.hex", "w", encoding="ascii") as wr:
        for ins in program:
            print("".join(f"{x:08x}" for x in reversed(ins.encode())), file=im)
            if ins.op == I.HALT:
                break
            model.execute(ins)
            if ins.op == I.VOP:
                fn = (ins.w[5] >> 16) & 255
                n = 2 if fn == I.V_ARGMAX else 1 if fn in I.REDUCE else ins.w[3] >> 16
                dst = ins.w[0]
                for i, value in enumerate(model.tget(dst + np.arange(n)).view(np.uint32)):
                    print(f"{dst+i:08x}{value:08x}", file=wr)
    # Sanity checks independent of the bit-level instruction model.
    x = init[:2048].astype(np.float64)
    rms = x * init[2048:4096] / np.sqrt(np.mean(x*x) + 1e-5)
    np.testing.assert_allclose(model.tget(2048 + np.arange(2048)), rms, rtol=2e-5)
    np.testing.assert_allclose(model.tget(np.arange(2048)), x+rms, rtol=2e-5, atol=1e-6)
    gate = init[4608:5376].astype(np.float64)
    swiglu = (gate / (1 + np.exp(-gate))) * init[5376:6144]
    np.testing.assert_allclose(model.tget(10000 + np.arange(768)), swiglu, rtol=2e-5)
    logits = init[4096:4161].astype(np.float64)
    prob = np.exp(logits - logits.max())
    np.testing.assert_allclose(model.tget(9000 + np.arange(65)), prob / prob.sum(), rtol=2e-5)
    np.testing.assert_array_equal(model.tget(np.array([9200, 9201])), [-0.5, 105])
    np.savetxt("seed.hex", init.view(np.uint32), fmt="%08x")
    with open("act.hex", "w", encoding="ascii") as out:
        for block in range(6):
            codes = model.act[0, block*128:(block+1)*128].tobytes()
            offsets = model.adoff[0, block].tobytes()
            scale = model.ascale[0, block].tobytes()
            print((codes + scale + offsets)[::-1].hex(), file=out)
    print("Verified RMSNorm, residual, stable Softmax, first-maximum index and SwiGLU")


if __name__ == "__main__":
    build()
