"""Shell/BIST only: --self-test, --rtl-test, --build, or --board.

No ISA/model execution. --board never loads firmware or unloads drivers: the
operator must stop old owners, unload linux_transport, load the newly verified
bit.bin through FPGA Manager, then run this script as root on the board.
The platform must independently keep PL0 at 100 MHz and set HP0/HP1 to 128-bit:
unloading the old driver can gate PL0. Firmware loading alone does not set PS
clocks/AFI widths. Read-only preflight rejects this state before touching CSR.
DDR must be reserved no-map at 0x20000000..0x5fffffff. /dev/mem uses O_SYNC,
uncached mappings, full readback and an explicit AArch64 DSB SY/ISB fence.
No passwords/keys, kernel edits, automatic SSH, reboot, or board programming.
"""

import argparse
import contextlib
import ctypes
from datetime import datetime, timezone
import difflib
import hashlib
import json
import mmap
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import time
import unittest
from unittest.mock import patch


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
SHELL = "rtl/shell/hsa_zcu102_shell.sv"
TOP = "boards/zcu102/hsa_shell_bringup_top.sv"
TCL = "boards/zcu102/build_hsa_shell.tcl"
CSR, DDR, SPAN = 0xA0000000, 0x20000000, 0x40000000
CHANNEL = 0x20000000
ID, ABI, GEOMETRY = 0x48534131, 0x00010000, 0x280
MASKS = (0xffffffffffffffff, 0x5555555555555555, 0xaaaaaaaaaaaaaaaa)
FENCE_CODE = struct.pack("<III", 0xd5033f9f, 0xd5033fdf, 0xd65f03c0)
STORE32_CODE = struct.pack("<III", 0xb9000001, 0xd5033f9f, 0xd65f03c0)


def need(value, reason):
    if not value:
        raise RuntimeError(reason)


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def save(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def git_info():
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def fresh(prefix, directory=None):
    path = Path(directory) if directory else ROOT / "output" / (prefix + stamp())
    path.mkdir(parents=True, exist_ok=False)
    return path


def args_for(source, dest, channels, rows, mode):
    values = (source, dest, channels, rows, mode)
    if any(type(x) is not int for x in values):
        raise ValueError("Integer arguments required")
    if not (channels in (1, 2, 3) and 1 <= rows <= 256 and mode in (0, 1, 2)):
        raise ValueError("Invalid channel mask, row count or mask mode")
    if min(source, dest) < 0 or max(source, dest) + rows > CHANNEL // 64:
        raise ValueError("Row extent outside channel aperture")
    if not (source + rows <= dest or dest + rows <= source):
        raise ValueError("Overlapping source/destination")
    return [source, dest, channels, rows, mode, 0, 0, 0]


def reference(data, channel, row, mode, previous):
    if len(data) != 64 or len(previous) != 64 or channel not in (0, 1) or mode not in (0, 1, 2):
        raise ValueError("64-byte lines, channel 0/1 and mask 0/1/2 required")
    return bytes((value ^ 0xa5 ^ channel ^ (row & 255) ^ index) if MASKS[mode] >> index & 1
                 else previous[index] for index, value in enumerate(data))


def perf_decode(words):
    if len(words) != 7 or words[0] not in (0, 1):
        raise ValueError("Invalid perf record")
    return {"valid": bool(words[0]), "busy_cycles": words[1] | words[2] << 32,
            "stall_cycles": words[3] | words[4] << 32, "commits": words[5] | words[6] << 32}


def perf_snapshot(read, write=None):
    # Reading 0x100 atomically snapshots all lanes and returns live seq.valid.
    # Read it exactly once, before the remaining words of the frozen records.
    if write is None:
        return [perf_decode([read(0x100 + i * 32 + k * 4) for k in range(7)]) for i in range(8)]
    write(0x80, 1)
    # Read all stored fields BEFORE the read-trigger at 0x100 can replace them.
    words = [[None if i == 0 and k == 0 else read(0x100 + i * 32 + k * 4)
              for k in range(7)] for i in range(8)]
    words[0][0] = read(0x100)
    return [perf_decode(record) for record in words]


def mmio_write32(store, mapping, offset, value):
    need(type(offset) is int and offset % 4 == 0 and 0 <= offset <= len(mapping) - 4, "CSR offset invalid")
    need(type(value) is int and 0 <= value <= 0xffffffff, "32-bit CSR value required")
    # ctypes scalar setters may READ the destination before writing it. SNAP is
    # write-only: use exactly STR W1,[X0], then DSB SY, without any preceding LDR.
    store(ctypes.addressof(ctypes.c_char.from_buffer(mapping)) + offset, value)


def validate_report(report):
    need(report.get("schema") == "hsa-shell-bringup-v1", "Report schema mismatch")
    need(report.get("evidence") in ("pc-unit", "rtl", "implementation", "board"), "Unknown evidence")
    need(type(report.get("passed")) is bool and isinstance(report.get("cases"), list), "Invalid report fields")
    if report["evidence"] == "board" and report["passed"]:
        need(bool(report.get("boot_id")) and len(report["cases"]) >= 3, "Incomplete board evidence")


class Fence:
    """Fixed AArch64 fence and write-only STR routines in a sealed RX page."""
    def __init__(self):
        need(platform.machine().lower() in ("aarch64", "arm64"), "AArch64 board required")
        self.page = mmap.mmap(-1, mmap.PAGESIZE, prot=mmap.PROT_READ | mmap.PROT_WRITE)
        code = FENCE_CODE + STORE32_CODE
        self.page[:len(code)] = code
        self.address = ctypes.addressof(ctypes.c_char.from_buffer(self.page))
        libgcc = ctypes.CDLL("libgcc_s.so.1")
        clear = getattr(libgcc, "__clear_cache")
        clear.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        clear.restype = None
        clear(ctypes.c_void_p(self.address), ctypes.c_void_p(self.address + len(code)))
        libc = ctypes.CDLL(None, use_errno=True)
        libc.mprotect.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int)
        need(libc.mprotect(self.address, mmap.PAGESIZE, mmap.PROT_READ | mmap.PROT_EXEC) == 0,
             "Cannot create fixed RX fence; no unsafe barrier fallback")
        self.function = ctypes.CFUNCTYPE(None)(self.address)
        self.store32 = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32)(self.address + len(FENCE_CODE))
        scratch = ctypes.c_uint32(0)
        self.store32(ctypes.addressof(scratch), 0x12345678)
        need(scratch.value == 0x12345678, "Fixed STR self-test failed")

    def __call__(self):
        self.function()


def board_preflight():
    need(platform.system() == "Linux" and os.geteuid() == 0, "Run as root in your own ZCU102 terminal")
    need(not Path("/sys/module/linux_transport").exists() and not Path("/dev/otpu_linux").exists(),
         "Legacy OpenTPU driver must be quiesced/unloaded by operator before programming this new ABI")
    node = Path("/sys/firmware/devicetree/base/reserved-memory/opentpu@20000000")
    need((node / "reg").read_bytes() == struct.pack(">4I", 0, DDR, 0, SPAN), "Exact 1 GiB reservation required")
    need((node / "no-map").exists() and not (node / "reusable").exists(), "Non-reusable no-map required")
    ranges = re.findall(r"(?m)^\s*([0-9a-f]+)-([0-9a-f]+) : System RAM$", Path("/proc/iomem").read_text())
    need(bool(ranges), "Cannot verify Linux RAM ownership")
    for first, last in ranges:
        low, high = int(first, 16), int(last, 16)
        need(high < DDR or low >= DDR + SPAN, "Reserved aperture overlaps System RAM")
    need(any(int(last, 16) for _, last in ranges), "Masked iomem cannot prove ownership")
    need(Path("/sys/class/fpga_manager/fpga0/state").read_text().strip() == "operating", "FPGA not operating")
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def clock_rate(summary):
    lines = [line.split() for line in summary.splitlines()]
    header = next((words for words in lines if words and words[0] == "clock" and "rate" in words), None)
    row = next((words for words in lines if words and words[0] == "pl0_ref"), None)
    need(header is not None and row is not None, "Cannot verify PL0 from debugfs clk_summary")
    return int(row[header.index("rate")])


def validate_ps(info):
    need(info["pl0_ref_ctrl"] & (1 << 24), "PL0 gated off; platform clock owner required before CSR access")
    need(abs(info["pl0_rate_hz"] - 100000000) <= 100000, "PL0 must be configured to 100 MHz")
    need(all(info[name] & 3 == 0 for name in ("hp0_rd", "hp0_wr", "hp1_rd", "hp1_wr")),
         "HP0/HP1 AFI must both be configured to 128-bit before DDR access")
    need(info["hpm0_width"] & 0x300 == 0, "HPM0 AFI width must be 32-bit before CSR access")


def ps_preflight(fd):
    # Addresses verified against generated psu_init.c and the accepted transport.
    # Never write PS configuration or run psu_init against a live Linux DDR system.
    info = {"pl0_rate_hz": clock_rate(Path("/sys/kernel/debug/clk/clk_summary").read_text())}
    for name, address in {"pl0_ref_ctrl": 0xff5e00c0, "hp0_rd": 0xfd380000, "hp0_wr": 0xfd380014,
                          "hp1_rd": 0xfd390000, "hp1_wr": 0xfd390014, "hpm0_width": 0xfd615000}.items():
        with mmap.mmap(fd, 4096, prot=mmap.PROT_READ, offset=address & ~4095) as page:
            info[name] = struct.unpack_from("<I", page, address & 4095)[0]
    validate_ps(info)
    return info


def board(out):
    report = {"schema": "hsa-shell-bringup-v1", "passed": False, "evidence": "board", "cases": [],
              "source_sha256": sha(__file__), "kernel": platform.release(), "python": platform.python_version(),
              "full_shell_acceptance": False, "known_limitations": [],
              "snapshot_methods": ["write-0x80", "read-0x100"]}
    registers = memory = None
    fd = None
    verified = False
    try:
        report["boot_id"] = board_preflight()
        fence = Fence()
        fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
        report["ps_preflight"] = ps_preflight(fd)
        registers = mmap.mmap(fd, 4096, offset=CSR)
        memory = mmap.mmap(fd, SPAN, offset=DDR)

        def read(offset):
            need(offset % 4 == 0 and 0 <= offset < 4096, "CSR offset invalid")
            fence()
            value = ctypes.c_uint32.from_buffer(registers, offset).value
            fence()
            return value

        def write(offset, value):
            fence()
            mmio_write32(fence.store32, registers, offset, value)
            fence()

        def wait(mask, value, count=None):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                status = read(12)
                need(not status & 0x12, "Shell reports ERROR/AXI_ERR: " + hex(status))
                if status & mask == value and (count is None or read(0x20) == count):
                    return status
                time.sleep(.001)
            raise RuntimeError("Timeout; STOP requested, reserved memory must remain quarantined")

        report["identity"] = {"id": read(0), "abi": read(4), "geometry": read(0x40)}
        need(report["identity"] == {"id": ID, "abi": ABI, "geometry": GEOMETRY}, "Wrong Shell identity/geometry")
        verified = True
        write(8, 0)
        wait(0xe9, 0x69)
        for i in range(8):
            write(0x60 + i * 4, 0x12340000 + i)
            need(read(0x60 + i * 4) == 0x12340000 + i, "ARG readback failed")
        write(0x10, 0)
        write(0x14, 1)  # Legal Shell descriptor only: no IMEM execution in this image.
        for channels, mode, rows in [(1, 0, 4), (2, 0, 4), (3, 0, 8), (3, 1, 8), (3, 2, 8)]:
            write(8, 0)
            wait(0xe9, 0x69)
            write(8, 4)
            args = args_for(1024, 2048, channels, rows, mode)
            expected = []
            for channel in range(2):
                if not channels >> channel & 1:
                    continue
                for row in range(rows):
                    source = channel * CHANNEL + args[0] * 64 + row * 64
                    dest = channel * CHANNEL + args[1] * 64 + row * 64
                    data = bytes((b + row * 7 + channel * 31) & 255 for b in range(64))
                    previous = bytes((0x5a + b + row) & 255 for b in range(64))
                    memory[source:source + 64], memory[dest:dest + 64] = data, previous
                    fence()
                    need(memory[source:source + 64] == data and memory[dest:dest + 64] == previous,
                         "DDR initialization readback mismatch")
                    expected.append((source, dest, data, reference(data, channel, row, mode, previous)))
            for i, value in enumerate(args):
                write(0x60 + i * 4, value)
            started = time.perf_counter()
            write(8, 1)
            expected_count = rows * (1 + (channels == 3))
            status = wait(0xe9, 0xe9, expected_count)
            elapsed = (time.perf_counter() - started) * 1000
            fence()
            for source, dest, data, result in expected:
                need(memory[source:source + 64] == data and memory[dest:dest + 64] == result,
                     "Real DDR loopback/mask mismatch")
            report["progress"] = {"channels": channels, "rows": rows, "mask_mode": mode,
                                  "status": status, "ddr_verified": True}
            save(out / "report.json", report)
            write_snapshots = perf_snapshot(read, write)
            snapshots = perf_snapshot(read)
            need(snapshots == write_snapshots, "Explicit and read-triggered snapshots differ")
            need(snapshots[0]["valid"] and snapshots[0]["commits"] == 1, "Test seq_perf mismatch")
            need(snapshots[1]["valid"] and snapshots[1]["commits"] == expected_count, "Test dma_perf mismatch")
            need(all(not item["valid"] for item in snapshots[2:]), "Inactive perf lanes must be invalid")
            report["cases"].append({"channels": channels, "rows": rows, "mask_mode": mode, "status": status,
                                    "host_ms": elapsed, "perf": snapshots, "write_snapshot": write_snapshots,
                                    "snapshot_paths_equal": True, "passed": True})
            write(8, 0)
        need(Path("/proc/sys/kernel/random/boot_id").read_text().strip() == report["boot_id"], "Board rebooted")
        report["scope"] = "Real Shell/BIST DDR loopback, not hsa_core or model performance"
        report["passed"] = True
        report["full_shell_acceptance"] = True
        validate_report(report)
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        if verified:
            mmio_write32(fence.store32, registers, 8, 0)
            fence()
        if memory is not None:
            memory.close()
        if registers is not None:
            registers.close()
        if fd is not None:
            os.close(fd)
        save(out / "report.json", report)
        print(out / "report.json", flush=True)


def testbench():
    """Reuse the frozen, independent AXI slave model and CSR drivers, not DUT answers."""
    original = (ROOT / "tests/rtl/tb_hsa_zcu102_shell.sv").read_text(encoding="utf-8")
    top = (ROOT / TOP).read_text(encoding="utf-8")
    declarations = []
    for direction, width, name in re.findall(r"(input|output) wire\s*(\[[^]]+\])?\s*(\w+)\s*[,\n]", top):
        declarations.append("  logic " + width + " " + name + ";")
    model = original[original.index("  logic [1:0] arready"):original.index("  task automatic ticks")]
    tasks = original[original.index("  task automatic ticks"):original.index("  task automatic configure")]
    return '''`timescale 1ns/1ps
module tb_hsa_shell_bringup;
  import hsa_config_pkg::*;
  localparam config_t C=preset(0);
''' + "\n".join(declarations) + '''
  logic clk=0,rst=1;
  assign aclk=clk;
  assign aresetn=!rst;
  wire hp_rst_n=aresetn;
  always #5 clk<=~clk;
  initial begin #1000000; $fatal(1,"watchdog"); end
  hsa_shell_bringup_top dut(.*);
  wire run=dut.run,load_req=dut.load_req,clear_req=dut.clear_req;
  wire [1:0] n_rvalid=dut.n_rvalid;
  wire [1023:0] n_rdata=dut.n_rdata;
''' + model + tasks + '''
  logic [31:0] value;
  int wanted;
  initial begin
    s_axil_arvalid=0;s_axil_araddr=0;s_axil_arprot=0;s_axil_awvalid=0;s_axil_awaddr=0;s_axil_awprot=0;
    s_axil_wvalid=0;s_axil_wdata=0;s_axil_wstrb=0;s_axil_bready=0;s_axil_rready=0;
    for(int i=0;i<2;i++) begin read_count[i]=0;last_read[i]=0;ar_count[i]=0;aw_count[i]=0;end
    ticks(4);rst=0;ticks(10);
    csr_read(0,value);assert(value==32'h48534131);
    csr_write('h010,0);csr_write('h014,1);
    for(int mode=0;mode<3;mode++) for(int channels=1;channels<=3;channels++) begin
      csr_write(8,0);ticks(5);csr_write(8,4);
      for(int w=0;w<128;w++) for(int b=0;b<16;b++) memory_words[w][b*8 +:8]=8'(w+b);
      csr_write('h060,0);csr_write('h064,8);csr_write('h068,32'(channels));
      csr_write('h06c,3);csr_write('h070,32'(mode));
      csr_write('h074,0);csr_write('h078,0);csr_write('h07c,0);
      wanted=channels==3 ? 6 : 3;
      csr_write(8,1);
      value=0;
      while(value!=32'(wanted)) csr_read('h020,value);
      csr_read('h00c,value);assert((value & 32'he9)==32'he9 && (value & 32'h12)==0);
      for(int ch=0;ch<2;ch++) if(((channels>>ch)&1)!=0) for(int row=0;row<3;row++) for(int b=0;b<64;b++) begin
        logic [7:0] expected_byte;
        expected_byte=8'(ch*64+32+row*4+b/16+b%16);
        if(mode==0 || (mode==1 && b%2==0) || (mode==2 && b%2==1))
          expected_byte=8'(ch*64+row*4+b/16+b%16)^8'ha5^8'(ch)^8'(row)^8'(b);
        assert(memory_words[ch*64+32+row*4+b/16][(b%16)*8 +:8]==expected_byte)
          else $fatal(1,"loopback byte mismatch");
      end
      csr_write('h080,1);csr_read('h114,value);assert(value==1);
      csr_read('h134,value);assert(value==32'(wanted));
      $display("PASS LOOPBACK channels=%0d mask=%0d rows=3",channels,mode);
    end
    $display("PASS BRINGUP NINE LOOPBACK CASES");
    $finish;
  end
endmodule
'''


def command(args, out, name):
    with (out / (name + ".log")).open("wb") as stream:
        proc = subprocess.run(list(map(str, args)), cwd=out, stdout=stream, stderr=subprocess.STDOUT)
    return {"argv": list(map(str, args)), "exit_code": proc.returncode, "log_sha256": sha(out / (name + ".log"))}


def rtl_test(out):
    tb = out / "tb_hsa_shell_bringup.sv"
    tb.write_text(testbench(), encoding="utf-8")
    base = ["wsl.exe", "-d", "Ubuntu-24.04", "--cd", ROOT, "--exec"]
    common = ["--sv", "-Wall", "-Wno-UNUSEDPARAM", "-Wno-UNUSEDSIGNAL", "-f",
              "rtl/filelists/hsa_zcu102_shell.f", TOP]
    commands = []
    steps = [
        ("lint", base + ["verilator", "--lint-only", *common, "--top-module", "hsa_shell_bringup_top"]),
        ("compile", base + ["verilator", "--binary", *common, "--timing", "--assert", "-Wno-TIMESCALEMOD",
                            "--top-module", "tb_hsa_shell_bringup", str(tb.relative_to(ROOT)).replace("\\", "/"),
                            "-Mdir", str((out / "obj").relative_to(ROOT)).replace("\\", "/"), "-j", "2"]),
        ("simulate", base + [str((out / "obj/Vtb_hsa_shell_bringup").relative_to(ROOT)).replace("\\", "/")])]
    for name, args in steps:
        row = command(args, out, name)
        commands.append(row)
        save(out / "report.json", {"schema": "hsa-shell-bringup-v1", "passed": False,
                                   "evidence": "rtl", "cases": [], "commands": commands})
        need(row["exit_code"] == 0, f"{name} failed: {out / (name + '.log')}")
    log = (out / "simulate.log").read_bytes()
    need(b"PASS BRINGUP NINE LOOPBACK CASES" in log and log.count(b"PASS LOOPBACK") == 9, "Missing RTL PASS")
    save(out / "report.json", {"schema": "hsa-shell-bringup-v1", "passed": True, "evidence": "rtl",
                               "cases": ["channels 1/2/3 x masks 0/1/2"], "commands": commands})
    print(out / "report.json", flush=True)


@contextlib.contextmanager
def drive_alias():
    """Temporary ASCII view of the same repository for the old Vivado IP tools."""
    need(os.name == "nt", "Vivado build requires this Windows installation")
    drives = ctypes.windll.kernel32.GetLogicalDrives()
    letter = next(chr(i + 65) for i in range(25, 3, -1) if not drives >> i & 1)
    drive = letter + ":"
    subprocess.run(["subst", drive, str(ROOT)], check=True)
    try:
        yield Path(drive + "/")
    finally:
        buf = ctypes.create_unicode_buffer(32768)
        ctypes.windll.kernel32.QueryDosDeviceW(drive, buf, len(buf))
        if buf.value.casefold() == ("\\??\\" + str(ROOT)).casefold():
            subprocess.run(["subst", drive, "/D"], check=True)


def build(out):
    report = {"schema": "hsa-shell-bringup-v1", "passed": False, "evidence": "implementation", "cases": [],
              "git": git_info(), "board_tested": False, "source_sha256": {p: sha(ROOT / p) for p in (
                  SHELL, TOP, TCL, "boards/zcu102/hsa_shell_selftest.py")}}
    save(out / "report.json", report)
    for name in report["source_sha256"]:
        destination = out / "sources" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, destination)
    with drive_alias() as alias:
        work = alias / out.relative_to(ROOT)
        args = ["D:/Xilinx/Vivado/2018.3/bin/vivado.bat", "-mode", "batch", "-notrace", "-source", alias / TCL,
                "-tclargs", work]
        report["process"] = command(args, out, "vivado")
    try:
        file = out / "metrics.tsv"
        report["metrics"] = {k: bytes.fromhex(v).decode("utf-8") for k, v in (
            line.split("\t") for line in file.read_text().splitlines())} if file.exists() else {}
        need(report["process"]["exit_code"] == 0 and report["metrics"].get("passed") == "1",
             "Vivado failed; inspect metrics.tsv and vivado.log")
        metrics = report["metrics"]
        need(float(metrics["wns_ns"]) >= 0 and float(metrics["tns_ns"]) == 0 and
             metrics["latch_count"] == "0", "Implementation acceptance failed")
        report["artifacts"] = {p.name: {"bytes": p.stat().st_size, "sha256": sha(p)} for p in (
            out / "hsa_shell.bit", out / "hsa_shell.bit.bin", out / "impl_utilization.rpt",
            out / "impl_timing_summary.rpt")}
        need(all(sha(ROOT / p) == value for p, value in report["source_sha256"].items()), "Source changed during build")
        report["passed"] = True
    finally:
        save(out / "report.json", report)
        print(out / "report.json", flush=True)


class UnitTests(unittest.TestCase):
    def test_mmio_store_without_scalar_setter(self):
        mapping = bytearray(4096)
        calls = []
        mmio_write32(lambda address, value: calls.append((address, value)), mapping, 0x80, 1)
        self.assertEqual(calls, [(ctypes.addressof(ctypes.c_char.from_buffer(mapping)) + 0x80, 1)])
        self.assertEqual(mapping, bytearray(4096))
        self.assertEqual(struct.unpack("<III", STORE32_CODE), (0xb9000001, 0xd5033f9f, 0xd65f03c0))
        for offset, value in [(-4, 1), (1, 1), (4096, 1), (0, -1), (0, 1 << 32)]:
            with self.assertRaises(RuntimeError):
                mmio_write32(lambda *args: self.fail("Invalid store dispatched"), mapping, offset, value)

    def test_explicit_snapshot_before_read_trigger(self):
        operations = []

        def read(offset):
            operations.append(("read", offset))
            return 1 if offset & 31 == 0 else 0

        records = perf_snapshot(read, lambda offset, value: operations.append(("write", offset, value)))
        self.assertEqual(operations[0], ("write", 0x80, 1))
        self.assertEqual(operations[-1], ("read", 0x100))
        self.assertEqual(len(operations), 57)
        self.assertEqual(sum(op == ("read", 0x100) for op in operations), 1)
        self.assertTrue(all(record["valid"] for record in records))

    def test_snapshot_read_order(self):
        offsets = []

        def read(offset):
            offsets.append(offset)
            return 1 if offset & 31 == 0 else 0

        records = perf_snapshot(read)
        self.assertEqual(offsets, [0x100 + lane * 32 + word * 4 for lane in range(8) for word in range(7)])
        self.assertEqual(offsets.count(0x100), 1)
        self.assertEqual(len(records), 8)
        self.assertTrue(all(record["valid"] for record in records))

    def test_ps_preflight(self):
        self.assertEqual(clock_rate("clock count count count rate accuracy\npl0_ref 0 0 0 99990005 0"), 99990005)
        info = dict(pl0_rate_hz=99990005, pl0_ref_ctrl=1 << 24, hp0_rd=0, hp0_wr=0,
                    hp1_rd=0, hp1_wr=0, hpm0_width=0)
        validate_ps(info)
        for key, bad in [("pl0_ref_ctrl", 0), ("pl0_rate_hz", 200000000), ("hp0_rd", 1),
                         ("hp0_wr", 2), ("hp1_rd", 1), ("hp1_wr", 2), ("hpm0_width", 0x100)]:
            with self.assertRaises(RuntimeError):
                validate_ps(dict(info, **{key: bad}))
        with self.assertRaises(RuntimeError):
            clock_rate("missing clock data")

    def test_arguments(self):
        self.assertEqual(args_for(1024, 2048, 3, 8, 2), [1024, 2048, 3, 8, 2, 0, 0, 0])
        for args in [(-1, 2, 1, 1, 0), (0, 0, 1, 1, 0), (0, 2, 0, 1, 0), (0, 2, 4, 1, 0),
                     (0, 512, 1, 257, 0), (0, 512, 1, 1, 3), (0, CHANNEL // 64, 1, 1, 0)]:
            with self.assertRaises(ValueError):
                args_for(*args)

    def test_transform(self):
        data, old = bytes(range(64)), bytes([0x77] * 64)
        for channel in (0, 1):
            for mode in range(3):
                got = reference(data, channel, 3, mode, old)
                for b in range(64):
                    self.assertEqual(got[b], (data[b] ^ 0xa5 ^ channel ^ 3 ^ b) if MASKS[mode] >> b & 1 else old[b])

    def test_perf_and_schema(self):
        self.assertEqual(perf_decode([1, 1, 2, 3, 4, 5, 6])["commits"], 5 | 6 << 32)
        validate_report({"schema": "hsa-shell-bringup-v1", "evidence": "pc-unit", "passed": True, "cases": []})
        with self.assertRaises(RuntimeError):
            validate_report({"schema": "hsa-shell-bringup-v1", "evidence": "board", "passed": True, "cases": []})

    def test_no_git(self):
        for exc in (OSError(), subprocess.CalledProcessError(1, "git")):
            with patch("subprocess.check_output", side_effect=exc):
                self.assertIsNone(git_info())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ("self-test", "rtl-test", "build", "board"):
        mode.add_argument("--" + name, action="store_true")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    directory = args.output_dir
    if args.board and directory is None:
        directory = Path.cwd() / ("hsa-shell-board-" + stamp())
    out = fresh("hsa-shell-bitstream-" if args.build else "hsa-shell-selftest-", directory)
    if args.self_test:
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(UnitTests))
        save(out / "report.json", {"schema": "hsa-shell-bringup-v1", "evidence": "pc-unit",
                                   "passed": result.wasSuccessful(), "tests": result.testsRun, "cases": [],
                                   "source_sha256": sha(__file__)})
        print(out / "report.json")
        return 0 if result.wasSuccessful() else 1
    if args.rtl_test:
        rtl_test(out)
    elif args.build:
        build(out)
    else:
        board(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
