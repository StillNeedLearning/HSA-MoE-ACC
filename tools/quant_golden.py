"""Omni QUANT 数值与存储参考模型。只依赖 NumPy，按逻辑结果建模，不计时钟。"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

D = 128
MCOLS, ACT_ROWS, ACT_BLOCKS = 4, 16, 128
LANES = 8
F32 = np.float32


def _ftz(x):
    """OpenTPU 在 FP32 运算前后把非规格化数冲为带符号的零。"""
    x = np.asarray(x, dtype=F32)
    return np.where(np.abs(x) < np.finfo(F32).tiny, np.copysign(F32(0), x), x)


def _recip_positive(peak):
    """按 OpenTPU ISA Arithmetic 的 RECIP 规则计算非负峰值的倒数。"""
    # 把峰值分解为 a * 2**k，a 在 [1, 2)。零行单独处理。
    valid = (peak > 0) & (peak < F32(2**126))
    mantissa, exponent = np.frexp(np.where(valid, peak, F32(1)))
    a = mantissa * F32(2)
    y = (np.uint32(0x7EF311C3) - a.view(np.uint32)).view(F32)
    for _ in range(2):
        y = y * (F32(2) - a * y)
    y = y + y * (F32(1) - a * y)
    return np.where(valid, np.ldexp(y, 1 - exponent), F32(0))


@dataclass
class Quantized:
    q: np.ndarray       # int8  [行, 元素]
    sa: np.ndarray      # fp32  [行]
    da: np.ndarray      # uint8 [行, 组]，QACT 每块 4 组，QST 每块 1 组

    def reconstruct(self):
        """近似恢复预缩放后的浮点数，仅用于看量化误差。"""
        width = self.q.shape[1] // self.da.shape[1]
        shifts = np.repeat(self.da.astype(np.int32), width, axis=1)
        return np.ldexp(self.q.astype(F32) * self.sa[:, None], -shifts)


def _matrix(x):
    x = np.asarray(x, dtype=F32)
    if x.ndim == 1:
        x = x[None, :]
    if x.ndim != 2 or not x.size or x.shape[1] % D:
        raise ValueError("输入应为一行或多行，且每行长度是 128 的正整数倍")
    # FP multipliers (including the unity prescale) canonicalize NaNs.
    return np.where(np.isnan(x), np.uint32(0x7FC00000).view(F32), _ftz(x))


def q8(x):
    """Round ties to even, saturate infinities and map NaNs to zero."""
    x = _ftz(x)
    return np.clip(np.rint(np.where(np.isnan(x), F32(0), x)), -127, 127).astype(np.int8)


def _quantize(x, group, row_mode):
    # 1. 整行共用 Sa。inv 必须单独算，不能用 1/Sa 替代。
    # Compare sign-cleared bit patterns to preserve the ISA ordering for Inf/NaN.
    magnitudes = x.view(np.uint32) & np.uint32(0x7FFFFFFF)
    peak_bits = magnitudes.max(axis=1)
    peak = peak_bits.view(F32)
    sa = np.where(np.isnan(peak), peak, _ftz(peak * F32(1 / 127)))
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        inv = _ftz(F32(127) * _recip_positive(peak))

        # 2. 找最大的 d，使得组峰值 * 2**d 不超过行峰值。
        groups = x.reshape(len(x), -1, group)
        maxima = magnitudes.reshape(groups.shape).max(axis=2)
        da = np.zeros(maxima.shape, dtype=np.uint8)
        if not row_mode:
            # Adding one exponent unit doubles a normal magnitude. Keep
            # arithmetic wide so even the candidates above Inf cannot wrap.
            scaled = maxima.astype(np.uint64)
            for _ in range(31):
                scaled += 1 << 23
                da += (maxima != 0) & (scaled <= peak_bits[:, None])

        # 3. 先放大量化因子，再乘输入。半整数取偶，饱和到 [-127, 127]。
        gain = np.ldexp(inv[:, None], da.astype(np.int32))
        product = _ftz(groups * gain[:, :, None])
        # 很小的非零行可能令 gain 溢出，此时 0 * inf 对应码 0。
        q = q8(product).reshape(x.shape)
    return Quantized(q, sa, da)


@dataclass
class ActWrite(Quantized):
    ab: int             # 第一个目标块号
    dup: bool

    @property
    def records(self):
        """每个块一条 uint64，位 63..0 为 {da3,da2,da1,da0,Sa}。"""
        offsets = self.da.reshape(len(self.q), -1, 4).astype(np.uint64)
        bits = self.sa.view(np.uint32).astype(np.uint64)[:, None]
        for i in range(4):
            bits = bits | (offsets[:, :, i] << (32 + 8 * i))
        return bits

    def blocks(self):
        """按逻辑行、块遍历 ACT 最终内容，含 DUP 副本。"""
        records = self.records
        for r in range(len(self.q) * (2 if self.dup else 1)):
            src = r % len(self.q)
            for k, data in enumerate(self.q[src].reshape(-1, D)):
                yield r, self.ab + k, data, int(records[src, k])


def qact(x, *, ab=0, row_mode=False, dup=False, rscale=None, cscale=None):
    """处理一条 QACT。行因子和列因子分别是一维数组。"""
    x = _matrix(x)
    rows, cols = x.shape
    if not isinstance(ab, (int, np.integer)) or not 0 <= int(ab) <= ACT_BLOCKS - cols // D:
        raise ValueError("ACT 块地址越界")
    if rows > ACT_ROWS or (dup and rows * 2 > MCOLS):
        raise ValueError("ACT 行数或 DUP 副本越界")
    for factor, size, shape in [(rscale, rows, (rows, 1)), (cscale, cols, (1, cols))]:
        if factor is not None:
            if np.shape(factor) != (size,):
                raise ValueError(f"缩放因子需要 {size} 个元素")
            with np.errstate(over="ignore", invalid="ignore"):
                x = _matrix(x * _ftz(factor).reshape(shape))
    result = _quantize(x, D // 4, row_mode)
    return ActWrite(result.q, result.sa, result.da, int(ab), dup)


def qst(x, dram, *, dst, sdst, drs, es=1, row_mode=True, half=False):
    """执行普通 QST。原地更新一维 uint8 DDR 镜像，所有地址和步长均按字节计。"""
    if not isinstance(dram, np.ndarray) or dram.ndim != 1 or dram.dtype != np.uint8:
        raise ValueError("dram 必须是一维 uint8 数组")
    for value in (dst, sdst, drs, es):
        if not isinstance(value, (int, np.integer)) or not 0 <= int(value) < 2**32:
            raise ValueError("地址和步长必须是无符号 32 位整数")
    dst, sdst, drs, es = map(int, (dst, sdst, drs, es))
    if es == 0 or (half and not row_mode):
        raise ValueError("QST requires nonzero ES and HALF requires ROW")
    x = _matrix(x)
    rows, cols = x.shape
    kb = cols // D
    stride = 4 if row_mode else 4 + 4 * ((kb + 3) // 4)
    end = sdst + rows * stride
    written = cols // 2 if half else cols
    if sdst % 4 or end > dram.size or dst + (rows - 1) * drs + (written - 1) * es >= dram.size:
        raise ValueError("QST 地址越界或尺度地址未按 4 字节对齐")
    addr = dst + np.arange(rows)[:, None] * drs + np.arange(written) * es
    if np.unique(addr).size != addr.size or ((addr >= sdst) & (addr < end)).any():
        raise ValueError("QST 码或尺度地址重叠")
    result = _quantize(x, D, row_mode)
    scales = np.zeros((rows, stride), np.uint8)
    scales[:, :4] = result.sa.astype("<f4").view(np.uint8).reshape(rows, 4)
    if not row_mode:
        scales[:, 4:4 + kb] = result.da
    dram[addr] = result.q[:, :written].view(np.uint8)
    dram[sdst:end] = scales.ravel()
    return result


def export_qact(directory, x, *, ab=0, dup=False, row_mode=False):
    """导出输入、分路标准答案和写请求列表。输入已经按连续行排列。"""
    x = np.asarray(x, dtype=F32)
    result = qact(x, ab=ab, dup=dup, row_mode=row_mode)
    out = Path(directory)
    out.mkdir(exist_ok=True, parents=True)
    np.savetxt(out / "input_fp32.mem", x.ravel().view(np.uint32), fmt="%08X")
    with (out / "act_int8.mem").open("w", encoding="ascii") as codes, \
         (out / "asc64.mem").open("w", encoding="ascii") as scales, \
         (out / "writes.csv").open("w", newline="", encoding="ascii") as f:
        writer = csv.writer(f)
        writer.writerow(["act_row", "act_idx", "act_we_hex", "act_data_hex", "act_dup",
                         "act_off", "asc_we", "asc_row", "asc_blk", "asc_data_hex"])
        for r, block, data, record in result.blocks():
            codes.writelines(f"{v:02X}\n" for v in data.view(np.uint8))
            scales.write(f"{record:016X}\n")
            if r >= len(result.q):  # DUP 的副本由 RAM 同时写入
                continue
            for i in range(0, D, LANES):
                packed = int.from_bytes(data[i:i + LANES].tobytes(), "little")
                writer.writerow([r, block * D + i, "FF", f"{packed:016X}", int(dup),
                                 len(result.q), int(i == 0), r if i == 0 else "",
                                 block if i == 0 else "", f"{record:016X}" if i == 0 else ""])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成 Omni QACT 的输入与标准答案")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--input", type=Path, help="一维或二维 .npy 文件，默认使用四组手算样例")
    source.add_argument("--pc12", action="store_true", help="生成与 PC 12 同形状的合成数据")
    parser.add_argument("--out", type=Path, default=Path("output/quant-golden"))
    parser.add_argument("--ab", type=int, default=0, help="ACT 起始块")
    parser.add_argument("--dup", action="store_true")
    parser.add_argument("--row-mode", action="store_true", help="将全部 da 置零")
    args = parser.parse_args()
    if args.input:
        x = np.load(args.input, allow_pickle=False)
    elif args.pc12:
        rng = np.random.default_rng(2026)
        x = rng.standard_normal((1, 16 * D)).astype(F32)
        x *= np.exp2(rng.integers(-32, 3, (1, 64))).repeat(32, axis=1)
    else:
        x = np.repeat([1, -0.25, 0.0625, 0], D // 4).astype(F32)
    result = export_qact(args.out, x, ab=args.ab, dup=args.dup, row_mode=args.row_mode)
    print(f"QACT  rows={len(result.q)}  KB={result.q.shape[1] // D}  ab={args.ab}  DUP={args.dup}")
    print(f"row 0  Sa={result.sa[0]:.10g}  asc_data=0x{result.records[0, 0]:016X}")
    print("group   input[0]   da    q[0]   reconstructed[0]")
    restored = result.reconstruct()
    for g in range(4):
        i = g * (D // 4)
        print(f"{g:5}  {x.flat[i]:9.5g}  {result.da[0,g]:3}  {result.q[0,i]:6}  {restored[0,i]:17.8g}")
    print(args.out.resolve())
