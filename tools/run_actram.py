"""Run OpenTPU (default) or the non-scaffold HSA B ACT RAM (--hsa) in XSim."""
import argparse
import csv
from datetime import datetime
from pathlib import Path
import subprocess
import sys

import numpy as np
from quant_golden import qact


ROOT = Path(__file__).resolve().parents[1]
TB = ROOT / "tests/actram"
RTL = ROOT / "third_party/opentpu/rtl"


def prepare(out):
    vectors = []
    for name, args in [("single", []), ("pc12", ["--pc12"])]:
        folder = out / name
        subprocess.run([sys.executable, "-B", str(ROOT / "tools/quant_golden.py"),
                        "--out", str(folder), *args], check=True)
        data = bytes.fromhex((folder / "act_int8.mem").read_text())
        scales = (folder / "asc64.mem").read_text().splitlines()
        for k, record in enumerate(scales):
            vectors.append((data[128*k:128*k+128], int(record, 16)))
    rng = np.random.default_rng(17)
    for rows, blocks in [(4, 1), (2, 2), (2, 1)]:
        x = rng.standard_normal((rows, blocks * 128)).astype("f")
        x *= np.exp2(rng.integers(-6, 6, (rows, blocks*4))).repeat(32, axis=1)
        for _, _, codes, scale in qact(x).blocks():
            vectors.append((codes.tobytes(), scale))
    if len(vectors) != 27 or any(len(x) != 128 for x, _ in vectors):
        raise ValueError("Unexpected golden dimensions")
    (out / "codes.mem").write_text("".join(x[::-1].hex() + "\n" for x, _ in vectors))
    (out / "scales.mem").write_text("".join(f"{s:016x}\n" for _, s in vectors))
    return vectors


SCENARIOS = [
    "单块写入与读回", "写入延迟和字节掩码", "关闭读使能后保持输出",
    "复位取消在途写入", "连续 16 块 · PC 12 同形状", "四行并行读取 · 块 34",
    "两行复制为四行 · DUP", "分列选取块 16 与 17", "行组隔离和末行末块",
    "PC 12 同形状 · 16 块同时写入行 0、1", "尺度晚到两拍 · 原行和副本同步更新",
    "尾列保持 · 只更新前三列的读口",
]


def hsa_checks(cycles, reads):
    pc12 = [r for r in cycles if r["case"] == "10" and r["we"] != "00"]
    if (len(pc12) != 256 or any(r["we"] != "ff" or int(r["w_idx"]) != i*8
                                or int(r["swe"]) != (i % 16 == 0)
                                for i, r in enumerate(pc12))):
        raise ValueError("Unexpected PC12 write sequence")
    late = [r for r in cycles if r["case"] == "11"]
    t_code, = [int(r["ns"]) for r in late if r["we"] == "ff"]
    t, = [int(r["ns"]) for r in late if r["swe"] == "1"]
    use, = [int(r["ns"]) for r in late if r["r_use"] == "1"]
    samples = [(int(r["sample_ns"]), int(r["col"]), int(r["block"]))
               for r in reads if r["case"] == "11"]
    if (t != t_code + 20 or use != t + 40 or
            samples != [(ns, col, 15) for ns in (t+31, t+50) for col in (0, 1)]):
        raise ValueError("Unexpected FRZ-006 read timing")
    return f"""<h2>场景 11 · 从较晚的尺度写入开始计时</h2>
    <p>块 15 的最后 8 个码在 {t_code} ns 写入接口，尺度在 {t} ns 才送达。
    两列的尺度在 {t+30} ns 同时落入 RAM。同沿探测会看到新码和旧尺度，因此 r_use 为 0。
    测试台在 {use} ns 发起有效读，在 {t+50} ns 上升沿采到匹配的新码与新尺度。</p>
    <p>在波形中对照 last8、commit_scale0、commit_scale1、r_use、scale0 和 scale1。
    场景 12 还检查了第 3 列在其他列读取新块时保持原值。</p>"""


def report(out, vectors, hsa=False):
    with (out / "readback.csv").open() as f:
        reads = list(csv.DictReader(f))
    with (out / "cycles.csv").open() as f:
        cycles = list(csv.DictReader(f))
    # Cross-check serialized data independently of the SV array slicing.
    patch = bytearray(vectors[0][0])
    patch[0:8:2] = bytes([2, 4, 6, 8])
    vectors = vectors + [(bytes(patch), 0x030201003f800000)]
    expected = [[0], [0]*4+[27], [27], [27], list(range(1, 17)), [17, 18, 19, 20],
                [21, 23, 21, 23, 22, 24, 22, 24], [21, 23, 22, 24], [26, 25, 17, 18, 19, 20]]
    if hsa:
        tail = vectors[16][0][:-8] + bytes.fromhex("efcdab8967452301")
        vectors.extend([(tail, vectors[16][1]), (tail, 0x030201003f800000)])
        expected.extend([[i for i in range(1, 17) for _ in range(2)],
                         [28, 28, 29, 29], [24, 21, 23, 21]])
    if len(reads) != sum(map(len, expected)):
        raise ValueError("Unexpected number of readbacks")
    sections = []
    for case, ids in enumerate(expected, 1):
        rows = [r for r in reads if int(r["case"]) == case]
        table = ""
        for r, idx in zip(rows, ids, strict=True):
            observed = (bytes.fromhex(r["data_hex"])[::-1], int(r["scale_hex"], 16))
            if observed != vectors[idx]:
                raise ValueError(f"Golden mismatch at {r['sample_ns']} ns")
            row = int(r["group"]) * 4 + int(r["col"])
            address = "保持" if case == 3 else f'{row} / {r["block"]}'
            shown = observed[0][-8:] if case == 11 else observed[0][:8]
            table += (f'<tr><td>{r["sample_ns"]}</td><td>{address}</td>'
                      f'<td>{shown.hex(" ").upper()}</td><td>{observed[1]:016X}</td></tr>')
        sections.append(f"""<details><summary><b>{case:02}</b> {SCENARIOS[case-1]}
          <small>{len(ids)} 次通过</small></summary><div><table>
          <tr><th>采样 ns</th><th>行 / 块</th><th>{"末" if case == 11 else "前"} 8 字节 · 地址递增</th><th>尺度记录</th></tr>
          {table}</table></div></details>""")
    edges = [r for r in cycles if r["case"] == "2"]
    if len(edges) != 5 or [r["commit_col0"] for r in edges] != list("00010"):
        raise ValueError("Unexpected write pipeline")
    grid = ""
    for key, title in [("ns", "上升沿 / ns"), ("we", "输入 we"), ("we_i", "第一级 we_i"),
                       ("we_h", "第二级 we_h"), ("commit_col0", "写入 RAM"),
                       ("r_use", "允许消费"), ("first8", "读口低 8 位")]:
        grid += f"<tr><th>{title}</th>"
        for edge in edges:
            v = edge[key] if key != "first8" else edge[key][-2:].upper()
            active = v not in ("0", "00", "7F") and key != "ns"
            grid += f'<td class="{"on" if active else ""}">{v}</td>'
        grid += "</tr>"
    page = (TB/"report.html").read_text(encoding="utf-8")
    page = page.replace("@TARGET@", "HSA-Omni-ACC · B 版" if hsa else "OpenTPU")
    page = page.replace("@COUNT@", str(len(expected))).replace("@READS@", str(len(reads)))
    page = page.replace("@HSA_DETAILS@", hsa_checks(cycles, reads) if hsa else "")
    page = page.replace("@GRID@", grid).replace("@CASES@", "".join(sections))
    (out/"report.html").write_text(page.replace("@DATE@", datetime.now().strftime("%Y-%m-%d %H:%M")),
                                   encoding="utf-8")
    print(f"Verified all {len(reads)} readbacks:", out/"report.html")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bin", type=Path, default=Path("D:/Xilinx/Vivado/2018.3/bin"))
    parser.add_argument("--hsa", action="store_true", help="Test hsa_actram, PROFILE_B, scaffold off")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    out = (args.out or ROOT / "output" / ("hsa-actram" if args.hsa else "actram")).resolve()
    out.mkdir(exist_ok=True, parents=True)
    (out/"report.html").write_text("Run incomplete. Check simulator logs.", encoding="utf-8")
    vectors = prepare(out)
    sources = [RTL/"tech/generic/otpu_tech_ram.sv", RTL/"mem/otpu_actram.sv"]
    if args.hsa:
        sources = ["-d", "HSA_ACTRAM_TEST"]
        for line in (ROOT/"rtl/filelists/hsa_actram.f").read_text(encoding="utf-8").splitlines():
            item = line.strip()
            if item.startswith("+incdir+"):
                sources.extend(["-i", ROOT/item.removeprefix("+incdir+")])
            elif item and not item.startswith("//"):
                sources.append(ROOT/item)
    for tool, flags in [
        ("xvlog", ["--sv", *sources, TB/"tb_actram.sv"]),
        ("xelab", ["-debug", "typical", "-timescale", "1ns/1ps", "work.tb_actram",
                   "-s", "actram_sim"]),
        ("xsim", ["actram_sim", "-wdb", "actram.wdb", "-tclbatch", (TB/"run.tcl").as_posix()]),
    ]:
        cmd = [str(args.bin.resolve() / (tool + ".bat")), *map(str, flags)]
        result = subprocess.run(cmd, cwd=out, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=240)
        (out / (tool + ".txt")).write_bytes(result.stdout)
        print(result.stdout.decode(errors="replace"))
        result.check_returncode()
    if (b"ACTRAM_PASS checks=86" if args.hsa else b"ACTRAM_PASS checks=46") not in result.stdout.splitlines():
        raise RuntimeError("Simulation incomplete, see xsim.txt")
    for filename in ["actram.wdb", "actram.vcd"]:
        if not (out/filename).stat().st_size:
            raise RuntimeError(f"Missing waveform {filename}")
    report(out, vectors, args.hsa)


if __name__ == "__main__":
    main()
