"""Run W8 MM fixtures on OpenTPU and/or HSA RTL in the same no-stall BFM."""
import argparse
from pathlib import Path
import re
import subprocess as sp
import sys

ROOT = Path(__file__).resolve().parents[3]
BUILD = ROOT / "output/mxu/r0_compare"
TB = ROOT / "tests/mxu/tb/tb_hsa_mxu.sv"
PKGS = ["rtl/pkg/hsa_config_pkg.sv", "rtl/pkg/hsa_isa_pkg.sv", "rtl/pkg/hsa_types_pkg.sv"]
UPSTREAM = ["top/otpu_pkg", "vpu/otpu_fp", "vpu/otpu_fpipe", "tech/generic/otpu_tech_ram",
            "tech/generic/otpu_tech_dsp", "mxu/otpu_mxu"]
# Port A/B use word addresses. ACT and TMEM return after one cycle.
# The upstream unit does not report a command error. Only legal W8 vectors are used.
ADAPTER = """
  initial begin
    if ($bits(otpu_pkg::cmd_t) != $bits(hsa_types_pkg::cmd_t)) $fatal(1, "cmd_t mismatch");
  end
  assign probe_r0 = 1'b1;
  assign probe_issue = u_dut.pop;
  assign probe_state = '0;
  assign probe_base_row = 8'(u_dut.cg * 4);
  assign mxu_err = hsa_types_pkg::ERR_NONE;
  assign act_ruse = |act_ren;
  otpu_mxu #(
    .D(C.D), .MCOLS(C.MCOLS), .ROWS(C.ACT_ROWS), .DEPTH(C.FIFO_DEPTH),
    .LANES(C.ULANES), .TLANES(C.LANES), .IMPL(C.MXU_IMPL), .CL(C.MXU_CL),
    .E(C.MXU_E), .WG(1), .AB(32), .TQ(1), .DAW(C.AW)
  ) u_dut (
    .clk(clk), .rst(rst), .clk_f(clk_f),
    .start(mxu_start), .go(mxu_go), .cmd(otpu_pkg::cmd_t'(mxu_cmd)),
    .rdy(mxu_rdy), .done(mxu_done), .computing(),
    .pf_level(pf_level), .pf_starve(pf_starve), .pf_block(pf_blocked), .pf_u(), .pf_uv(),
    .act_blk(act_rblk), .act_blk2(act_rblk2), .act_hi(act_rhi), .act_grp(act_rgrp),
    .act_ren(act_ren), .act_data(act_rdata), .act_scale(act_rscale),
    .a_req(mxu_a_req), .a_addr(mxu_a_addr), .a_gnt(mxu_a_gnt),
    .a_rvalid(mxu_a_rvalid), .a_rdata(mxu_a_rdata),
    .b_req(mxu_b_req), .b_addr(mxu_b_addr), .b_gnt(mxu_b_gnt),
    .b_rvalid(mxu_b_rvalid), .b_rdata(mxu_b_rdata),
    .w_req(), .w_addr(), .w_gnt(1'b0), .w_bv('0), .w_bd('0), .w_slot(), .w_one(),
    .p_clk(clk), .p_we('0), .p_q('0), .p_slot('0), .p_d('0), .p_cnt('0),
    .t_ren(mx_ren), .t_raddr(mx_raddr), .t_rdata(mx_rdata),
    .t_wen(mx_wen), .t_waddr(mx_waddr), .t_wdata(mx_wdata),
    .t_gnt(mxu_gnt), .t_lost(mx_lost), .t_rben(mx_rben), .t_rbad(mx_rbad)
  );
"""


def build(target, jobs):
    # Use the shared TB's +clean mode and scoreboard unchanged for HSA.
    src = TB.read_text(encoding="utf-8")
    if '$test$plusargs("clean")' not in src:
        raise RuntimeError("Need a TB with +clean")
    if target == "r0":
        # The systolic implementation can read multiple banks in a single cycle.
        # Validate the complete union instead of assuming one-hot bank addresses.
        src = src.replace("mx_rben !== (8'b1 << addr[2:0])", "!mx_rben[addr[2:0]]")
        where = "      if (mx_lost) losses++;"
        src = src.replace(where, where + """
      if (!mx_lost) begin
        logic [7:0] bank_union;
        bank_union = 0;
        for (int i=0; i<8; i++) if (mx_ren[i]) bank_union[mx_raddr[i*32+:3]] = 1;
        if (mx_rben !== bank_union) $fatal(1, "bad R0 bank mask");
      end
""")
        src = src[:src.index("  hsa_mxu #(")] + ADAPTER + src[src.index("  always #5 clk"):]
        files = ["-Wno-fatal"] + PKGS + [f"third_party/opentpu/rtl/{name}.sv" for name in UPSTREAM]
        # Verilator 5.020 rejects 'mk' shadowing a package function and a function
        # result index in a TQ-only assertion. Keep both checks and upstream intact.
        upstream = (ROOT / files[-1]).read_text(encoding="utf-8")
        upstream, keys = re.subn(r"\bmk(?= *\[)", "r0_max_key", upstream)
        upstream, checks = re.subn(r"bk_ad\(rq_ad, rq_en\)\[b\]", "r0_check_banks[b]", upstream)
        if keys != 4 or checks != 2:
            raise RuntimeError("Unrecognized upstream MXU version")
        anchor = "    always_ff @(posedge clk) if (!rst && ea_t) rb_a"
        upstream = upstream.replace(anchor, "    wire [TLANES-1:0][31:0] r0_check_banks = bk_ad(rq_ad, rq_en);\n" + anchor)
        BUILD.mkdir(exist_ok=True, parents=True)
        temp = BUILD / "otpu_mxu.sv"
        if not temp.exists() or temp.read_text(encoding="utf-8") != upstream:
            temp.write_text(upstream, encoding="utf-8")
        files[-1] = str(temp)
    else:
        files = ["-GVARIANT=2" if target == "r3" else "-GVARIANT=1", "-f",
                 "rtl/filelists/hsa_mxu.f", "tests/mxu/assertions/hsa_mxu_sva.sv"]
    out = BUILD / target
    out.mkdir(exist_ok=True, parents=True)
    source = out / "tb_hsa_mxu.sv"
    if not source.exists() or source.read_text(encoding="utf-8") != src:
        source.write_text(src, encoding="utf-8")
    cmd = ["verilator", "--binary", "--sv", "--assert", "--timing", "-j", str(jobs),
           "--top-module", "tb_hsa_mxu", "--Mdir", str(out), *files, str(source)]
    with (out / "build.log").open("w", encoding="utf-8") as log:
        result = sp.run(cmd, cwd=ROOT, stdout=log, stderr=sp.PIPE, text=True)
        log.write(result.stderr)
    sys.stderr.write(result.stderr)
    result.check_returncode()
    # R0 has existing width diagnostics. Fail on any new category or TB warning.
    if target == "r0":
        for line in result.stderr.splitlines():
            if line.startswith("%Warning") and not re.search(
                    r"^%Warning-WIDTH(?:EXPAND|TRUNC): .*/otpu_(pkg|mxu)\.sv:", line):
                raise RuntimeError(line)
    return out / "Vtb_hsa_mxu"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dut", choices=["r0", "r1", "r3", "all"], default="all")
    p.add_argument("--real", type=Path, help="extra directory with real_*.memh")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--label", default="", help="optional suffix to keep comparison CSVs separate")
    args = p.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_]*", args.label):
        p.error("invalid CSV label")
    files = sorted((ROOT / "tests/mxu/vectors/fixtures").glob("w8_*.memh"))
    if len(files) < 3:
        p.error("standard W8 fixtures missing")
    if args.real:
        real = sorted(args.real.resolve().glob("real_*.memh"))
        if not real:
            p.error("real vectors missing")
        files.extend(real)
    sp.run(["verilator", "--version"], check=True)
    rows = ["dut,fixture,cycles,writes,A,B"]
    for dut in (["r0", "r1", "r3"] if args.dut == "all" else [args.dut]):
        exe = build(dut, args.jobs)
        for path in files:
            result = sp.run([str(exe), "+seed=17", "+clean", f"+vector={path}"], cwd=BUILD,
                            stdout=sp.PIPE, stderr=sp.STDOUT, text=True)
            mm = re.search(r"cycles=(\d+) writes=(\d+) A=(\d+) B=(\d+) deny=0 replay=0", result.stdout)
            if result.returncode or not mm or "PASS MXU" not in result.stdout:
                raise SystemExit(f"{dut} {path.name} FAILED\n{result.stdout}")
            rows.append(",".join((dut, path.stem, *mm.groups())))
            print(rows[-1], flush=True)
    summary = BUILD / f"summary_{args.dut}{args.label}.csv"
    summary.write_text("\n".join(rows) + "\n", encoding="ascii")
    print(f"PASS {len(rows)-1} simulations. {summary}")


if __name__ == "__main__":
    main()
