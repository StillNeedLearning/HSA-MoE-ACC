"""Step 8.2: build minimal PS/control/PL-DDR-BIST, then volatile JTAG programming.

No Qwen/ISA core, boot flash, or Step 8.3. --probe-only only lists JTAG targets.
All generated RTL, projects, bitstreams and reports live in an external ASCII directory.
The original controller is staged byte-for-byte and never modified.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = ROOT / 'third_party/opentpu'
HOME = Path('D:/Xilinx/Vivado/2018.3')
SDK = Path('D:/Xilinx/SDK/2018.3')
SOURCE_NAMES = ['board_bringup.py', 'build_minimal.tcl', 'jtag_selftest.tcl']


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def manifest():
    return {p.relative_to(UPSTREAM).as_posix(): sha(p) for p in sorted(UPSTREAM.rglob('*')) if p.is_file()}


def git_head():
    try:
        return subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def tsv(path):
    result = {}
    if path.is_file():
        for line in path.read_text(encoding='utf-8').splitlines():
            k, v = line.split('\t', 1)
            result[k] = bytes.fromhex(v).decode('utf-8')
    return result


def run(command, work, name, timeout):
    log = work / (name + '.log')
    start = time.monotonic()
    print('START ' + name, flush=True)
    # Every argument is either a fixed flag or a validated ASCII path/word.
    for arg in command:
        if not re.fullmatch(r'[A-Za-z0-9_:/\\.=-]+', str(arg)):
            raise ValueError('Unsafe or non-ASCII command argument: ' + str(arg))
    with log.open('wb') as stream:
        p = subprocess.Popen(['cmd.exe', '/d', '/s', '/c', subprocess.list2cmdline([str(x) for x in command])],
                             cwd=work, stdout=stream, stderr=subprocess.STDOUT,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            code = p.wait(timeout=timeout)
        except BaseException:
            subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], capture_output=True, timeout=30)
            p.wait(timeout=30)
            raise
    record = {'command': [str(x) for x in command], 'exit_code': code,
              'host_elapsed_s': round(time.monotonic() - start, 3), 'log': str(log), 'log_sha256': sha(log)}
    save(work / (name + '-process.json'), record)
    print(f'END {name}: exit={code}', flush=True)
    return record


def make_rtl(path):
    slave = [('AWADDR', 32, 'input'), ('AWPROT', 3, 'input'), ('AWVALID', 1, 'input'), ('AWREADY', 1, 'output'),
             ('WDATA', 32, 'input'), ('WSTRB', 4, 'input'), ('WVALID', 1, 'input'), ('WREADY', 1, 'output'),
             ('BRESP', 2, 'output'), ('BVALID', 1, 'output'), ('BREADY', 1, 'input'),
             ('ARADDR', 32, 'input'), ('ARPROT', 3, 'input'), ('ARVALID', 1, 'input'), ('ARREADY', 1, 'output'),
             ('RDATA', 32, 'output'), ('RRESP', 2, 'output'), ('RVALID', 1, 'output'), ('RREADY', 1, 'input')]
    master = []
    for prefix in ('AW', 'AR'):
        master += [(prefix + field, width, 'output') for field, width in
                   [('ADDR', 40), ('LEN', 8), ('SIZE', 3), ('BURST', 2), ('LOCK', 1), ('CACHE', 4), ('PROT', 3), ('QOS', 4), ('VALID', 1)]]
        master += [(prefix + 'READY', 1, 'input')]
    master += [('WDATA', 32, 'output'), ('WSTRB', 4, 'output'), ('WLAST', 1, 'output'), ('WVALID', 1, 'output'),
               ('WREADY', 1, 'input'), ('BRESP', 2, 'input'), ('BVALID', 1, 'input'), ('BREADY', 1, 'output'),
               ('RDATA', 32, 'input'), ('RRESP', 2, 'input'), ('RLAST', 1, 'input'), ('RVALID', 1, 'input'), ('RREADY', 1, 'output')]
    # Board preset 3.2 uses a 33.330 MHz reference; Vivado derives 99,990,005 Hz for the requested PL0 clock.
    ports = ['(* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK", X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF S_AXI:M_AXI, ASSOCIATED_RESET aresetn, FREQ_HZ 99990005" *) input wire aclk',
             '(* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST", X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *) input wire aresetn']
    for bus, fields, protocol, address_width in [('S_AXI', slave, 'AXI4LITE', 32), ('M_AXI', master, 'AXI4', 40)]:
        for i, (field, width, direction) in enumerate(fields):
            parameter = f', X_INTERFACE_PARAMETER = "XIL_INTERFACENAME {bus}, PROTOCOL {protocol}, DATA_WIDTH 32, ADDR_WIDTH {address_width}, ID_WIDTH 0, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1"' if i == 0 else ''
            vector = f'[{width-1}:0] ' if width > 1 else ''
            ports.append(f'(* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 {bus} {field}"{parameter} *) {direction} wire {vector}{bus.lower()}_{field.lower()}')
    header = 'module minimal_ctrl_bist(\n' + ',\n'.join(ports) + '\n);\n'
    body = r'''
// This is a 16-word, single-beat DDR BIST, NOT an OpenTPU ISA executor.
wire run, ld_start;
wire [31:0] args [0:7];
reg [3:0] state;
localparam IDLE=0, WRITE=1, BRESPONSE=2, READADDR=3, READVALUE=4, DONE=5;
reg [4:0] index;
reg [31:0] seed;
reg aw_done, w_done, last_run;
reg failed, bus_error;
wire halted = state == IDLE || state == DONE;
wire writes_idle = state != WRITE && state != BRESPONSE;
wire [39:0] address = 40'h0010000000 + {33'd0,index,2'b00};
assign m_axi_awaddr = address;
assign m_axi_araddr = address;
assign m_axi_awlen = 0;
assign m_axi_arlen = 0;
assign m_axi_awsize = 2;
assign m_axi_arsize = 2;
assign m_axi_awburst = 1;
assign m_axi_arburst = 1;
assign m_axi_awlock = 0;
assign m_axi_arlock = 0;
assign m_axi_awcache = 3;
assign m_axi_arcache = 3;
assign m_axi_awprot = 0;
assign m_axi_arprot = 0;
assign m_axi_awqos = 0;
assign m_axi_arqos = 0;
assign m_axi_awvalid = state == WRITE && !aw_done;
assign m_axi_wvalid = state == WRITE && !w_done;
assign m_axi_wdata = seed ^ {27'd0,index};
assign m_axi_wstrb = 4'hf;
assign m_axi_wlast = 1;
assign m_axi_bready = state == BRESPONSE;
assign m_axi_arvalid = state == READADDR;
assign m_axi_rready = state == READVALUE;
always @(posedge aclk) begin
  if (!aresetn) begin
    state <= IDLE; index <= 0; seed <= 0; aw_done <= 0; w_done <= 0;
    failed <= 0; bus_error <= 0; last_run <= 0;
  end else begin
    last_run <= run;
    case (state)
      IDLE: if (run && !last_run) begin
        failed <= 0; bus_error <= 0; index <= 0; seed <= args[2]; aw_done <= 0; w_done <= 0;
        // Fixed small window: corrupted arguments must never write elsewhere.
        if (args[0] != 32'h10000000 || args[1] != 16) begin failed <= 1; state <= DONE; end
        else state <= WRITE;
      end
      WRITE: begin
        if (m_axi_awvalid && m_axi_awready) aw_done <= 1;
        if (m_axi_wvalid && m_axi_wready) w_done <= 1;
        if ((aw_done || m_axi_awready) && (w_done || m_axi_wready)) state <= BRESPONSE;
      end
      BRESPONSE: if (m_axi_bvalid) begin
        if (m_axi_bresp != 0) begin failed <= 1; bus_error <= 1; state <= DONE; end
        else if (!run) state <= DONE;
        else if (index == 15) begin index <= 0; state <= READADDR; end
        else begin index <= index + 1; aw_done <= 0; w_done <= 0; state <= WRITE; end
      end
      READADDR: if (m_axi_arready) state <= READVALUE;
      READVALUE: if (m_axi_rvalid) begin
        if (m_axi_rresp != 0 || !m_axi_rlast) begin failed <= 1; bus_error <= 1; state <= DONE; end
        else if (m_axi_rdata != (seed ^ {27'd0,index})) begin failed <= 1; state <= DONE; end
        else if (!run || index == 15) state <= DONE;
        else begin index <= index + 1; state <= READADDR; end
      end
      DONE: if (!run) state <= IDLE;
      default: begin failed <= 1; state <= DONE; end
    endcase
  end
end
// CALIB is a PS-init software precondition, NOT a PL DDR PHY calibration measurement.
// Fixed capability bits in the original register block do NOT assert that an ISA core exists here.
otpu_ctrl #(.CORE_KHZ(99990), .TRACE_DEPTH(0), .HAS_TEMP(0), .HAS_I2C(0),
  .DSTEP(0), .PAIR(0), .COLL_GATHER(0), .OUTER(0), .NCH(1), .BUILD_ID(32'hB1820001)) ctrl (
  .clk(aclk), .rst(!aresetn),
  .s_awaddr(s_axi_awaddr[11:0]), .s_awvalid(s_axi_awvalid), .s_awready(s_axi_awready),
  .s_wdata(s_axi_wdata), .s_wstrb(s_axi_wstrb), .s_wvalid(s_axi_wvalid), .s_wready(s_axi_wready),
  .s_bresp(s_axi_bresp), .s_bvalid(s_axi_bvalid), .s_bready(s_axi_bready),
  .s_araddr(s_axi_araddr[11:0]), .s_arvalid(s_axi_arvalid), .s_arready(s_axi_arready),
  .s_rdata(s_axi_rdata), .s_rresp(s_axi_rresp), .s_rvalid(s_axi_rvalid), .s_rready(s_axi_rready),
  .run(run), .ld_start(ld_start), .arg(args), .ld_addr(), .ld_n(),
  .ld_busy(1'b0), .halted(halted), .error(failed), .wait_to(1'b0), .icount(32'd0),
  .wr_idle(writes_idle), .axi_err(bus_error), .calib(2'b11), .ecc_ded(1'b0),
  .b_rd(1'b0), .b_wr(1'b0), .a_rd(1'b0), .a_wr(1'b0), .b_wait(1'b0), .temp_v(1'b0), .temp(12'd0),
  .mxu_busy(1'b0), .mxu_mac(1'b0), .vpu_busy(1'b0), .qnt_busy(1'b0), .dma_busy(1'b0), .tmem_deny(1'b0),
  .mxu_starve(1'b0), .dram_rd(1'b0), .dram_wr(1'b0), .dram_wait(1'b0), .instr(2'b00),
  .tr_en(), .tr_stop(), .tr_clear(), .tr_addr(), .tr_count(32'd0), .tr_drop(32'd0), .tr_busy(1'b0), .tr_rdata(64'd0),
  .i2c_lo(), .i2c_in(5'b11111), .x2_card(), .x2_ncards(), .x2_lrst(), .coll_wd(), .coll_status(8'd0),
  .x2_seq(16'd0), .x2_c_we(), .x2_c_addr(), .x2_c_wd(), .x2_c_rd(32'd0)
);
endmodule
'''
    # Vivado 2018.3 BD module references require a Verilog top file. Keep the
    # original controller's SystemVerilog unpacked ARG array behind a flat adapter.
    engine, controller = body.split('// CALIB is a PS-init', 1)
    engine = engine.replace('wire [31:0] args [0:7];', 'wire [31:0] arg0, arg1, arg2;')
    for i in range(3): engine = engine.replace(f'args[{i}]', f'arg{i}')
    ap = ['input wire aclk', 'input wire aresetn', 'output wire run', 'input wire halted',
          'input wire writes_idle', 'input wire failed', 'input wire bus_error',
          'output wire [31:0] arg0', 'output wire [31:0] arg1', 'output wire [31:0] arg2']
    for field, width, direction in slave:
        vector = f'[{width-1}:0] ' if width > 1 else ''
        ap.append(f'{direction} wire {vector}s_axi_{field.lower()}')
    adapter = 'module ctrl_adapter(\n' + ',\n'.join(ap) + '\n);\n'
    adapter += 'wire [31:0] args [0:7]; wire ld_start;\nassign arg0=args[0]; assign arg1=args[1]; assign arg2=args[2];\n'
    adapter += '// CALIB is a PS-init' + controller
    path.with_name('ctrl_adapter.sv').write_text(adapter, encoding='ascii')
    links = ['.aclk(aclk)', '.aresetn(aresetn)', '.run(run)', '.halted(halted)', '.writes_idle(writes_idle)',
             '.failed(failed)', '.bus_error(bus_error)', '.arg0(arg0)', '.arg1(arg1)', '.arg2(arg2)']
    links += [f'.s_axi_{f.lower()}(s_axi_{f.lower()})' for f, _, _ in slave]
    path.write_text(header + engine + 'ctrl_adapter regs(\n' + ',\n'.join(links) + '\n);\nendmodule\n', encoding='ascii')


def elf_symbols(path):
    """Read defined ELF64 little-endian symbols without a toolchain subprocess."""
    data = path.read_bytes()
    if data[:6] != b'\x7fELF\x02\x01':
        raise ValueError('Expected little-endian ELF64')
    section_offset = struct.unpack_from('<Q', data, 40)[0]
    section_size, section_count = struct.unpack_from('<HH', data, 58)
    sections = [struct.unpack_from('<IIQQQQIIQQ', data, section_offset + i*section_size)
                for i in range(section_count)]
    result = {}
    for section in sections:
        if section[1] != 2:
            continue
        strings = sections[section[6]]
        names = data[strings[4]:strings[4]+strings[5]]
        for offset in range(section[4], section[4]+section[5], section[9]):
            name, _, _, defined, value, _ = struct.unpack_from('<IBBHQQ', data, offset)
            if defined:
                label = names[name:names.index(b'\0', name)].decode('ascii')
                result[label] = value
    return result


def prepare_fsbl(out, build, patch):
    """Generate vendor FSBL outside Git; instrument only its generated copies."""
    hw = build/'project/minimal.runs/impl_1/system_wrapper.hwdef'
    script = out/'generate_fsbl.tcl'
    script.write_text(f'''set hw [open_hw_design {{{hw.as_posix()}}}]
generate_app -hw $hw -os standalone -proc psu_cortexa53_0 -app zynqmp_fsbl -dir fsbl
exit
''', encoding='ascii')
    generated = run([SDK/'bin/hsi.bat', '-mode', 'batch', '-source', script], out, 'fsbl_generate', 600)
    if generated['exit_code'] != 0:
        raise RuntimeError('FSBL generation failed')
    app = out/'fsbl'
    # AR71961 requires AR72113 for 2018.3. Official attachment URL is now 404;
    # this inspected source-only copy is retained by OpenWiFi, not an AMD download.
    # Pin the inspected bytes; never install it into the SDK or execute archive code.
    patch_sha = '555e3fdaacd6a1eb961859d5e0dcdf94721afb4ee53ecd923d6e50b564c4cbcd'
    if patch is None or sha(patch) != patch_sha:
        raise ValueError('Supply inspected AR72113 source archive via --fsbl-patch (SHA256 mismatch/missing)')
    patch_files = ('xfsbl_hooks.h', 'xfsbl_ddr_init.c', 'xfsbl_hooks.c')
    vendor_hashes = {name: sha(app/name) for name in patch_files}
    with zipfile.ZipFile(patch) as archive:
        if set(archive.namelist()) != set(patch_files):
            raise ValueError('Unexpected patch archive members')
        for name in patch_files:
            (app/name).write_bytes(archive.read(name))
    parameters = app/'zynqmp_fsbl_bsp/psu_cortexa53_0/include/xparameters.h'
    if '#define XPS_BOARD_ZCU102' not in parameters.read_text():
        raise RuntimeError('FSBL lacks ZCU102 DIMM detection macro')
    init = app/'xfsbl_initialization.c'
    vendor_init_sha = sha(init)
    original = init.read_text()
    anchor = '\tStatus = XFsbl_DdrInit();'
    if original.count(anchor) != 1:
        raise RuntimeError('Unexpected SDK DDR init call layout')
    start = original.index(anchor)
    end = original.index('#endif', start)
    instrumented = original[:end] + '\textern void Lab_DdrReady(void);\n\tLab_DdrReady();\n' + original[end:]
    instrumented += '''
/* Lab diagnostic: stop before boot device/partition handling, after DDR success. */
volatile u32 Lab_DdrReadyFlag = 0;
volatile unsigned char Lab_SpdData[20] = {0};
__attribute__((noinline,noreturn,used)) void Lab_DdrReady(void) {
    Lab_DdrReadyFlag = 0x44445231U;
    Xil_DCacheFlush();
    __asm__ volatile ("dsb sy" ::: "memory");
    while (1) { __asm__ volatile ("nop"); }
}
'''
    init.write_text(instrumented, encoding='ascii')
    ddr = app/'xfsbl_ddr_init.c'
    vendor_ddr_sha = sha(ddr)
    ddr_original = ddr.read_text()
    anchor = '\tStatus = memcmp(DdrData.SpdData, NewDimmId, sizeof(DdrData.SpdData));'
    if ddr_original.count(anchor) != 1:
        raise RuntimeError('Unexpected SDK SPD comparison layout')
    ddr.write_text(ddr_original.replace(anchor, '''\textern volatile unsigned char Lab_SpdData[20];
\tfor (Index = 0; Index < 20; Index++) { Lab_SpdData[Index] = DdrData.SpdData[Index]; }
''' + anchor), encoding='ascii')
    batch = out/'compile_fsbl.bat'
    batch.write_text(f'@echo off\ncall {SDK.as_posix()}/.settings64-SDK_Core_Tools.bat\n'
                     f'{SDK.as_posix()}/gnuwin/bin/make.exe -C fsbl\nexit /b %errorlevel%\n', encoding='ascii')
    compiled = run([batch], out, 'fsbl_compile', 600)
    elf = app/'executable.elf'
    if compiled['exit_code'] != 0 or not elf.is_file():
        raise RuntimeError('FSBL compilation failed')
    symbols = elf_symbols(elf)
    flag, spd = symbols['Lab_DdrReadyFlag'], symbols['Lab_SpdData']
    if not all(0xFFFC0000 <= address < 0x100000000 for address in (flag, spd)):
        raise RuntimeError('FSBL diagnostic data must reside in OCM')
    record = {'elf': str(elf), 'elf_sha256': sha(elf), 'hwdef_sha256': sha(hw),
              'flag_address': flag, 'spd_address': spd, 'sdk': str(SDK),
              'ar72113': {'archive_sha256': patch_sha, 'archive': str(patch),
                         'retrieved_from': 'https://raw.githubusercontent.com/open-sdr/openwifi/master/kernel_boot/72113-files.zip',
                         'official_advisory': 'https://docs.amd.com/r/en-US/71961/Solution',
                         'source_notice': 'inspected vendor source patch mirrored by OpenWiFi; official legacy attachment returns 404; not independently authenticated by AMD checksum',
                         'unpatched_sdk_source_sha256': vendor_hashes},
              'scope': 'vendor PS/SPD DDR init; generated copy instrumentation stops before boot-device handling',
              'vendor_initialization_sha256': vendor_init_sha,
              'vendor_ddr_source_sha256': vendor_ddr_sha,
              'generated_source_sha256': {p.name: sha(p) for p in (init, ddr, app/'psu_init.c', parameters)},
              'stages': [generated, compiled]}
    save(out/'fsbl.json', record)
    return record


def board_report(out, hardware, bit, before):
    good = (hardware.get('passed') == '1' and hardware.get('ddr_restored') == '1'
            and hardware.get('scratch_restored') == '1' and hardware.get('runs') == '4'
            and hardware.get('id') == str(0x4F545055) and hardware.get('regmap') == '5'
            and hardware.get('clock_khz') == '99990'
            and hardware.get('dap_preflight_passed') == '1'
            and hardware.get('fsbl_ready_flag') == str(0x44445231)
            and hardware.get('psu_initialized') == '1' and hardware.get('fpga_programmed') == '1'
            and hardware.get('apu_reset_and_halted') == '1' and hardware.get('jtag_frequency_restored') == '1')
    originals = hardware.get('ddr_original', '').split()
    restored = hardware.get('ddr_restore_readback', '').split()
    good = (good and len(originals) == 16 and originals == restored
            and hardware.get('scratch_original') == hardware.get('scratch_restore_readback'))
    for pattern in ('0xA55A5AA5', '0x5AA5A55A', '0x00000000', '0xFFFFFFFF'):
        good = good and hardware.get('scratch_test.' + pattern) == str(int(pattern, 0))
    runs = []
    for i in range(int(hardware.get('runs', '0'))):
        status = int(hardware[f'run.{i}.status'])
        readback = [int(x) for x in hardware[f'run.{i}.readback'].split()]
        seed = int(hardware[f'run.{i}.seed'], 0)
        good = (good and status & 9 == 9 and not status & 0x312
                and int(hardware[f'run.{i}.cycles']) > 0
                and readback == [seed ^ j for j in range(16)]
                and hardware.get(f'run.{i}.output_visible') == '1')
        runs.append({'run_id': f'ddr-bist-{i}', 'phase': 'prefill',
                     'phase_semantics': 'v1 phase enum reused for DDR BIST; NOT LLM prefill',
                     'cycles': int(hardware[f'run.{i}.cycles']), 'counters': None,
                     'completion': {'halted': bool(status & 1), 'wr_idle': bool(status & 8),
                                    'output_visible': hardware.get(f'run.{i}.output_visible') == '1'}})
    sources = {'boards/zcu102/' + n: sha(out / 'sources' / n) for n in SOURCE_NAMES}
    sources['third_party/opentpu/rtl/shell/otpu_ctrl.sv'] = before['rtl/shell/otpu_ctrl.sv']
    sources['generated/minimal_ctrl_bist.v'] = sha(out / 'input/minimal_ctrl_bist.v')
    sources['generated/ctrl_adapter.sv'] = sha(out / 'input/ctrl_adapter.sv')
    sources['tools/observability_report.py'] = sha(ROOT / 'tools/observability_report.py')
    return {'schema_version': 'observability-v1', 'evidence': 'board', 'passed': good,
            'meaning': 'Physical ZCU102 register and PL->PS-DDR BIST only; NOT model execution',
            'condition': {'target': 'ZCU102-xczu9eg-ffvb1156-2-e', 'implementation_id': 'minimal-ddr-bist-v1',
                'quantization': 'not-applicable-no-model', 'cache_state': 'cold', 'clock_khz': 99990.005,
                'model': {'id': 'no-model-board-ddr-selftest', 'revision': 'bist-v1',
                          'weights_sha256': hashlib.sha256(b'16-word-four-seed-DDR-BIST').hexdigest()},
                'workload': {'prompt': 'physical DDR BIST; no token inference', 'prompt_token_ids': [0],
                             'max_new_tokens': 1, 'batch_size': 1, 'context_capacity': 2, 'prefill_chunk': 1,
                             'sampling': 'greedy', 'kind': 'register-ddr-selftest'},
                'architecture': {'kind': 'PS-HPM0-ctrl-plus-PL-HP0-DDR-BIST', 'ddr_width_bits': 32,
                                 'ddr_address': '0x10000000', 'ddr_bytes': 64, 'no_isa_core': True},
                'environment': {'python': platform.python_version(), 'os': platform.platform(), 'vivado': '2018.3'},
                'transport': {'kind': 'JTAG-XSCT-DAP', 'data_path': 'PL AXI master -> HP0 -> PS DDR',
                              'cache_visibility': 'physical DAP readback with CPU execution halted'}},
            'provenance': {'source_sha256': sources, 'bitstream_sha256': sha(bit),
                           'registers_and_test': hardware,
                           'clock_source': 'preset 3.2: requested 100MHz, Vivado-derived 99990005Hz; psu_init programs divisors, CORE_KHZ rounded readback; not oscilloscope calibration',
                           'contract_placeholders': 'model/hash/token/sampling are required v1 placeholders; no weights or tokens',
                           'capability_warning': 'original ctrl fixed CAPS bits are not evidence of an instantiated compute core'},
            'samples': [{'request_id': 'physical-selftest-1', 'session_id': 'baremetal-jtag-1',
                         'status': 'ok' if good else 'error', 'warmup': False, 'output_tokens': 0,
                         'timing': {'ttft_ms': None, 'prefill_host_ms': None, 'decode_step_ms': None, 'inter_token_ms': None},
                         'pl_runs': runs or None, 'experts': None, 'transfers': None}]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--probe-only', action='store_true')
    modes.add_argument('--build-only', action='store_true', help='offline build; no JTAG access')
    modes.add_argument('--dap-only', action='store_true', help='physical DDR baseline diagnostic, no PL RUN; not final observability acceptance')
    modes.add_argument('--prepare-fsbl-only', action='store_true', help='offline FSBL preparation, requires --reuse-build')
    parser.add_argument('--reuse-fsbl', type=Path, help='external fsbl.json from this script, hash-checked against hardware export')
    parser.add_argument('--fsbl-patch', type=Path, help='external inspected source-only AR72113 archive, exact SHA256 required')
    parser.add_argument('--reuse-build', type=Path, help='previous ASCII build directory, read-only reuse after JTAG script corrections')
    args = parser.parse_args()
    if args.prepare_fsbl_only and not args.reuse_build:
        parser.error("--prepare-fsbl-only requires --reuse-build")
    out = Path('D:/workspace/moe_lab/output/zcu102-bringup') / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True, exist_ok=False)
    print('OUTPUT ' + str(out), flush=True)
    before = manifest()
    save(out / 'upstream-before.json', before)
    sources = out / 'sources'; sources.mkdir()
    for n in SOURCE_NAMES: shutil.copyfile(Path(__file__).parent / n, sources / n)
    (out / 'input').mkdir()
    shutil.copyfile(UPSTREAM / 'rtl/shell/otpu_ctrl.sv', out / 'input/otpu_ctrl.sv')
    make_rtl(out / 'input/minimal_ctrl_bist.v')
    status = {'kind': 'zcu102-bringup-progress', 'passed': False, 'git_head': git_head(), 'output': str(out), 'stages': []}
    server = None
    try:
        if not (args.build_only or args.prepare_fsbl_only):
            try:
                with socket.create_connection(('127.0.0.1', 3121), timeout=2): pass
            except OSError:
                server_log = (out / 'hw_server.log').open('wb')
                server = subprocess.Popen(['cmd.exe', '/d', '/c', str(HOME / 'bin/hw_server.bat'), '-s', 'tcp::3121'],
                                          cwd=out, stdout=server_log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
                time.sleep(3)
            probe = out / 'probe'; probe.mkdir()
            status['stages'].append(run([SDK/'bin/xsct.bat', sources/'jtag_selftest.tcl', 'probe', probe], out, 'probe', 120))
            status['probe'] = tsv(probe/'hardware.tsv')
            if status['probe'].get('passed') != '1': raise RuntimeError('JTAG target probe failed; see log')
        if args.probe_only:
            status['passed'] = True
        else:
            build = args.reuse_build.resolve() if args.reuse_build else out
            if args.reuse_build:
                for name in ('otpu_ctrl.sv', 'ctrl_adapter.sv', 'minimal_ctrl_bist.v'):
                    if sha(build/'input'/name) != sha(out/'input'/name):
                        raise RuntimeError('Reuse refused: RTL differs from built input: ' + name)
                if sha(build/'sources/build_minimal.tcl') != sha(sources/'build_minimal.tcl'):
                    raise RuntimeError('Reuse refused: build configuration source differs')
            if not args.reuse_build:
                status['stages'].append(run([HOME/'bin/vivado.bat', '-mode', 'batch', '-nojournal', '-nolog', '-notrace',
                                            '-source', sources/'build_minimal.tcl', '-tclargs', out], out, 'build', 7200))
            b = tsv(build/'build.tsv'); status['build'] = b
            if b.get('passed') != '1': raise RuntimeError('Vivado build failed; see build log and build.tsv')
            bit = build/'minimal.bit'
            inits = list((build/'project').rglob('psu_init.tcl'))
            if not inits or len({sha(p) for p in inits}) != 1: raise RuntimeError('Missing or ambiguous psu_init.tcl')
            status['bitstream'] = str(bit); status['bitstream_sha256'] = sha(bit)
            status['psu_init'] = str(inits[0]); status['psu_init_sha256'] = sha(inits[0])
            if args.build_only:
                status['passed'] = True
            else:
                if args.reuse_fsbl:
                    fsbl = json.loads(args.reuse_fsbl.read_text(encoding='utf-8'))
                    if (fsbl['elf_sha256'] != sha(Path(fsbl['elf'])) or fsbl['hwdef_sha256'] !=
                            sha(build/'project/minimal.runs/impl_1/system_wrapper.hwdef')):
                        raise RuntimeError('FSBL reuse hash mismatch')
                    symbols = elf_symbols(Path(fsbl['elf']))
                    if (fsbl['flag_address'] != symbols['Lab_DdrReadyFlag'] or
                            fsbl['spd_address'] != symbols['Lab_SpdData']):
                        raise RuntimeError('FSBL diagnostic address mismatch')
                else:
                    fsbl = prepare_fsbl(out, build, args.fsbl_patch)
                status['fsbl'] = fsbl
                if args.prepare_fsbl_only:
                    status['passed'] = True
                else:
                    hardware = out/'hardware'; hardware.mkdir()
                    mode = 'dap_only' if args.dap_only else 'test'
                    status['stages'].append(run([SDK/'bin/xsct.bat', sources/'jtag_selftest.tcl', mode, hardware, bit, inits[0],
                                                fsbl['elf'], fsbl['flag_address'], fsbl['spd_address']], out, 'hardware', 600))
                    h = tsv(hardware/'hardware.tsv')
                    if args.dap_only:
                        diagnostic = {'kind': 'physical-ddr-dap-diagnostic', 'evidence': 'board',
                                      'passed': h.get('passed') == '1' and h.get('dap_preflight_passed') == '1' and h.get('ddr_restored') == '1',
                                      'meaning': 'DDR DAP baseline only; no PL RUN, not observability-v1 final acceptance',
                                      'hardware': h, 'bitstream_sha256': sha(bit), 'build_directory': str(build), 'fsbl': fsbl}
                        save(out/'report.json', diagnostic)
                        status['passed'] = diagnostic['passed']
                    else:
                        report = board_report(out, h, bit, before)
                        report['provenance']['build_directory'] = str(build)
                        report['provenance']['fsbl'] = fsbl
                        report['provenance']['psu_init_sha256'] = sha(inits[0])
                        report['provenance']['build_result'] = b
                        save(out/'report.json', report)
                        validation = subprocess.run([sys.executable, str(ROOT/'tools/observability_report.py'), str(out/'report.json'),
                                                     '--output', str(out/'validation')], cwd=ROOT, text=True, capture_output=True, timeout=30)
                        (out/'validation.log').write_text(validation.stdout+validation.stderr, encoding='utf-8')
                        status['validation_exit_code'] = validation.returncode
                        status['passed'] = report['passed'] and validation.returncode == 0
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        status['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        after = manifest(); save(out/'upstream-after.json', after)
        status['upstream_unchanged'] = before == after
        status['passed'] = status['passed'] and status['upstream_unchanged']
        save(out/'progress.json', status)
        if not (out/'report.json').exists(): save(out/'report.json', status)
        if server is not None and server.poll() is None:
            subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'], capture_output=True, timeout=30)
    print(json.dumps({'passed': status['passed'], 'report': str(out/'report.json')}, ensure_ascii=False), flush=True)
    return 0 if status['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
