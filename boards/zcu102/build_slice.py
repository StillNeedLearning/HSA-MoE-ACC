"""Step 8.3b-1: offline Qwen compile, bridge simulation, complete PS/AXI implementation.

Never connects to a board. All generated data is outside Git in timestamp directories.
Target: configs/zcu102-qwen3-d128.toml. See the generated build-notes.md and report.json.
"""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = ROOT/'third_party/opentpu'
VIVADO = Path('D:/Xilinx/Vivado/2018.3/bin')
TARGET = ROOT/'configs/zcu102-qwen3-d128.toml'
OWN = ['configs/zcu102-qwen3-d128.toml', 'rtl/zcu102_slice_axi.sv', 'boards/zcu102/build_slice.py']
os.environ.update(PYTHONDONTWRITEBYTECODE='1', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                  HF_HUB_DISABLE_TELEMETRY='1', OTPU_BUILD_JOBS='1', OTPU_IMAGE_CACHE='0',
                  OTPU_IMG_CACHE='0', OTPU_PROG_CACHE='0', OMP_NUM_THREADS='2',
                  MKL_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2')
sys.path.insert(0, str(UPSTREAM))


def helper(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT/relative)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for data in iter(lambda: stream.read(8 << 20), b''):
            h.update(data)
    return h.hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def run(command, out, name, timeout):
    """ASCII paths only, record exact commands; terminate only our own process tree."""
    if str(command[0]) == sys.executable:
        launch = list(map(str,command))  # CreateProcessW directly supports the Chinese venv path.
    else:
        if any(not re.fullmatch(r'[A-Za-z0-9_:/\\.=-]+', str(x)) for x in command):
            raise ValueError('Unsafe/non-ASCII tool argument')
        launch = ['cmd.exe', '/d', '/s', '/c', subprocess.list2cmdline(list(map(str,command)))]
    start = time.monotonic()
    with (out/(name+'.log')).open('wb') as log:
        child = subprocess.Popen(launch,
                                 cwd=out, stdout=log, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            code = child.wait(timeout=timeout)
        except BaseException:
            subprocess.run(['taskkill','/PID',str(child.pid),'/T','/F'],capture_output=True,timeout=30)
            child.wait(timeout=30)
            raise
    data = dict(command=list(map(str,command)), exit_code=code,
                host_elapsed_s=round(time.monotonic()-start,3), log_sha256=sha(out/(name+'.log')))
    save(out/(name+'-process.json'), data)
    print(name+': exit='+str(code), flush=True)
    return data


def offline(out):
    """Compile actual model dimensions, verify locked weights, pack image; no execution."""
    from opentpu import target, isa
    from opentpu.llm import qwen3 as q
    os.chdir(ROOT)  # target.load's ':' variant syntax requires relative paths on Windows.
    t = target.load('configs/zcu102-qwen3-d128.toml')
    cfg = target.config(t)
    baseline = json.loads((ROOT/'configs/qwen3-int8-baseline.json').read_text(encoding='utf-8'))
    lock = json.loads((ROOT/baseline['asset_lock']).read_text(encoding='utf-8'))
    if lock['revision'] != baseline['revision'] or lock['model_id'] != baseline['model_id']:
        raise ValueError('Model lock metadata mismatch')
    assets = []
    model_dir = Path(baseline['asset_directory'])
    for entry in lock['files']:
        path = model_dir/entry['path']
        actual = sha(path)
        if actual != entry['sha256']:
            raise ValueError('Model asset SHA256 mismatch: '+entry['path'])
        assets.append(dict(path=entry['path'],sha256=actual,size_bytes=path.stat().st_size))
    spec = q.Spec.from_hf(model_dir)
    spec.check(cfg)
    image = spec.image(cfg, cap=128, rows=2, wformat='int8', head_format='int8')
    programs = []
    candidates = [('step-'+str(pos), image.compile_step(pos)[0]) for pos in (0,4,127)]
    candidates += [('prefill-two',image.compile_rows([(0,0),(0,1)],[1])[0])]
    program_bytes = 0
    for name, prog in candidates:
        words = isa.assemble(prog)
        if words.size > cfg.IMEM_WORDS:
            raise ValueError(name+' exceeds IMEM (32-bit words)')
        path = out/(name+'.bin'); words.tofile(path)
        program_bytes = max(program_bytes, path.stat().st_size)
        programs.append(dict(name=name, instructions=len(prog),words32=int(words.size),
                             sha256=sha(path), bytes=path.stat().st_size))
    print('Packing actual INT8 weights, no ISA/model execution',flush=True)
    weights = q.load_weights(model_dir)
    weights.CACHE = 0
    images = image.build(weights)
    packed = out/'qwen3-0.6b-int8.bin'; images[0].tofile(packed)
    # Leave room for the host's loaded program and alignment, not only weight arrays.
    required = image.nbytes + max(program_bytes, cfg.IMEM_WORDS*4) + (1<<20)
    if required > cfg.DRAM_BYTES:
        raise ValueError('Image plus program area exceeds the physical aperture')
    result = dict(passed=True,evidence='offline-compile-not-inference',model_id=baseline['model_id'],
                  revision=baseline['revision'], assets=assets,asset_lock_sha256=sha(ROOT/baseline['asset_lock']),
                  quantization='int8',head_format='int8',prompt=baseline['prompt'],
                  prompt_token_ids=baseline['expected_token_ids'],sampling='greedy',
                  context_capacity=128,model_rows=2,config=asdict(cfg),rtl_parameters=target.rtl_params(t),
                  compiler_function_sha256=hashlib.sha256(inspect.getsource(offline).encode()).hexdigest(),
                  image_bytes=image.nbytes,image_sha256=sha(packed),required_dram_bytes=required,
                  available_dram_bytes=cfg.DRAM_BYTES,programs=programs,
                  host_inputs='Embedding and RoPE supplied by host; no lookup tables in this image',
                  scope='Actual locked weights packed; two-token prefill and step programs compiled, never executed; no lookup-table/device-autonomous decode')
    save(out/'offline.json',result)
    return result


def interface_ports():
    slave=[('awaddr',12,'input'),('awvalid',1,'input'),('awready',1,'output'),('wdata',32,'input'),
           ('wstrb',4,'input'),('wvalid',1,'input'),('wready',1,'output'),('bresp',2,'output'),
           ('bvalid',1,'output'),('bready',1,'input'),('araddr',12,'input'),('arvalid',1,'input'),
           ('arready',1,'output'),('rdata',32,'output'),('rresp',2,'output'),('rvalid',1,'output'),('rready',1,'input')]
    master=[('awaddr',40,'output'),('awlen',8,'output'),('awsize',3,'output'),('awburst',2,'output'),
            ('awlock',1,'output'),('awcache',4,'output'),('awprot',3,'output'),('awvalid',1,'output'),
            ('awready',1,'input'),('wdata',512,'output'),('wstrb',64,'output'),('wlast',1,'output'),
            ('wvalid',1,'output'),('wready',1,'input'),('bresp',2,'input'),('bvalid',1,'input'),
            ('bready',1,'output'),('araddr',40,'output'),('arlen',8,'output'),('arsize',3,'output'),
            ('arburst',2,'output'),('arlock',1,'output'),('arcache',4,'output'),('arprot',3,'output'),
            ('arvalid',1,'output'),('arready',1,'input'),('rdata',512,'input'),('rresp',2,'input'),
            ('rlast',1,'input'),('rvalid',1,'input'),('rready',1,'output')]
    return slave,master


def stage(out, compiled):
    a = helper('slice_adapter','rtl/vivado2018_adapter.py')
    files = a.CORE + ['shell/otpu_ctrl.sv','shell/otpu_trace.sv','mem/otpu_xstg.sv',
                      'shell/otpu_afifo.sv','mem/otpu_native_dram.sv','shell/otpu_board.sv']
    changes = []
    for name in files:
        original = UPSTREAM/'rtl'/name
        raw = original.read_bytes()
        text,count = a.adapt(raw.decode('utf-8'))
        target = out/'input'/name; target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(text.encode('utf-8') if count else raw)
        changes.append(dict(file=name, original_sha256=sha(original), adapted_sha256=sha(target),
                            string_declarations_rewritten=count))
    shutil.copyfile(ROOT/'rtl/zcu102_slice_axi.sv', out/'input/zcu102_slice_axi.sv')
    params = dict(compiled['rtl_parameters'], CORE_KHZ=49995, CORE_KHZ1=49995,
                  BUILD_ID=0xB183B001, HAS_I2C=0, HOSTCAL=0)
    # Optional zero-valued knobs are explicit even where upstream derivation omits them.
    params.update(ACT_UCOLS=0, TMEM_PMP=0, MXU_PUMP=0, NAT_XPOST=0)
    lines = ['.'+k+'('+('"'+v+'"' if isinstance(v,str) else ("32'h%08x"%v if k in ('ARCH_HASH','BUILD_ID') else str(v)))+')' for k,v in params.items()]
    (out/'input/board_params.vh').write_text(',\n'.join(lines)+'\n',encoding='ascii')
    slave,master=interface_ports()
    ports=['(* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK", X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF S_AXI:M0_AXI:M1_AXI, ASSOCIATED_RESET aresetn, FREQ_HZ 49995002" *) input wire aclk',
           '(* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST", X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *) input wire aresetn']
    names=['aclk','aresetn']
    for bus,items in [('S_AXI',slave),('M0_AXI',master),('M1_AXI',master)]:
        for i,(field,width,direction) in enumerate(items):
            extra = f', X_INTERFACE_PARAMETER = "XIL_INTERFACENAME {bus}, PROTOCOL '+('AXI4LITE, DATA_WIDTH 32, ADDR_WIDTH 12' if bus=='S_AXI' else 'AXI4, DATA_WIDTH 512, ADDR_WIDTH 40, ID_WIDTH 0, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1')+'"' if i==0 else ''
            name=bus.lower()+'_'+field; names.append(name)
            ports.append(f'(* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 {bus} {field.upper()}"{extra} *) {direction} wire '+(f'[{width-1}:0] ' if width>1 else '')+name)
    top='module slice_bd_top(\n'+',\n'.join(ports)+'\n);\nzcu102_slice_axi u_accel(\n'+',\n'.join('.'+n+'('+n+')' for n in names)+'\n);\nendmodule\n'
    (out/'input/slice_bd_top.v').write_text(top,encoding='ascii')
    (out/'files.tcl').write_text('set rtl_files [list '+' '.join('{'+(out/'input'/x).as_posix()+'}' for x in files+['zcu102_slice_axi.sv','slice_bd_top.v'])+']\n',encoding='ascii')
    return changes


def bridge_sim(out):
    """Both channel bases, AW/W stalls, independent native handshakes, masks and errors."""
    slave,master=interface_ports()
    native=[('n_cvalid',1,'input'),('n_cready',1,'output'),('n_cwe',1,'input'),('n_caddr',23,'input'),
            ('n_wvalid',1,'input'),('n_wready',1,'output'),('n_wdata',512,'input'),('n_wmask',64,'input'),
            ('n_rvalid',1,'output'),('n_rdata',512,'output'),('n_wdone',16,'output'),('n_err',1,'output')]
    ports=native+[('m_axi_'+n,w,d) for n,w,d in master]
    decl='\n'.join(('reg ' if d=='input' else 'wire ')+(f'[{w-1}:0] ' if w>1 else '')+n+';' for n,w,d in ports)
    connection=',\n'.join('.'+n+'('+n+')' for n,_,_ in ports)
    tb='module bridge_case #(parameter [39:0] BASE=40\'h0020000000)(input clk,output reg done);\nreg rst;\n'+decl+'\n'
    tb+='zcu102_native_axi #(.BASE(BASE)) dut(.clk(clk),.rst(rst),'+connection+');\n'
    tb+=r'''
reg [511:0] memory [0:63];
reg [39:0] aw_addr, ar_addr;
reg [511:0] w_data;
reg [63:0] w_mask;
reg aw_seen,w_seen,read_pending;
reg error_write,error_last;
integer cycle,b_age,r_age,i,j;
integer writes,reads;
always @* begin
 m_axi_awready=(cycle%4==0) && !aw_seen;
 m_axi_wready=(cycle%5==1) && !w_seen;
 m_axi_arready=(cycle%3==0) && !read_pending;
end
always @(posedge clk) begin
 cycle<=cycle+1;
 if(rst) begin
  aw_seen<=0;w_seen<=0;read_pending<=0; b_age<=0;r_age<=0;
  m_axi_bvalid<=0;m_axi_rvalid<=0;m_axi_bresp<=0;m_axi_rresp<=0;m_axi_rlast<=1;
 end else begin
  if(m_axi_awvalid && m_axi_awready) begin
   if(m_axi_awlen!==0 || m_axi_awsize!==6 || m_axi_awburst!==1 || m_axi_awaddr<BASE || m_axi_awaddr>=BASE+40'h20000000) $fatal(1,"Bad AW");
   aw_addr<=m_axi_awaddr;aw_seen<=1;
  end
  if(m_axi_wvalid && m_axi_wready) begin w_data<=m_axi_wdata;w_mask<=m_axi_wstrb;w_seen<=1; if(!m_axi_wlast) $fatal(1,"WLAST"); end
  if(aw_seen && w_seen && !m_axi_bvalid) begin
   b_age<=b_age+1;
   if(b_age==4) begin
    for(integer b=0;b<64;b=b+1) if(w_mask[b]) memory[(aw_addr-BASE)/64%64][b*8+:8]<=w_data[b*8+:8];
    m_axi_bvalid<=1;m_axi_bresp<=error_write?2:0;
   end
  end
  if(m_axi_bvalid && m_axi_bready) begin m_axi_bvalid<=0;aw_seen<=0;w_seen<=0;b_age<=0;writes<=writes+1; end
  if(m_axi_arvalid && m_axi_arready) begin
   if(m_axi_arlen!==0 || m_axi_arsize!==6 || m_axi_arburst!==1 || m_axi_araddr<BASE || m_axi_araddr>=BASE+40'h20000000) $fatal(1,"Bad AR");
   ar_addr<=m_axi_araddr;read_pending<=1;r_age<=0;
  end
  if(read_pending && !m_axi_rvalid) begin
   r_age<=r_age+1;
   if(r_age==3) begin m_axi_rvalid<=1;m_axi_rdata<=memory[(ar_addr-BASE)/64%64];m_axi_rlast<=!error_last;end
  end
  if(m_axi_rvalid && m_axi_rready) begin m_axi_rvalid<=0;read_pending<=0;reads<=reads+1; end
  if(n_wdone!==writes[15:0]) $fatal(1,"Write counted before/without B acknowledgement");
 end
end
task command(input bit wr,input [22:0] addr);
 begin
  @(negedge clk);n_cvalid=1;n_cwe=wr;n_caddr=addr;
  do @(posedge clk); while(!n_cready);
  @(negedge clk);n_cvalid=0;
 end
endtask
task data(input [511:0] value,input [63:0] mask);
 begin
  @(negedge clk);n_wvalid=1;n_wdata=value;n_wmask=mask;
  do @(posedge clk); while(!n_wready);
  @(negedge clk);n_wvalid=0;
 end
endtask
task readback(input [22:0] addr);
 begin
  command(0,addr);
  do @(posedge clk); while(!n_rvalid);
  if(n_rdata!==memory[addr%64]) $fatal(1,"Readback mismatch");
 end
endtask
reg [511:0] pattern;
reg [22:0] address;
initial begin
 done=0;rst=1;cycle=0;writes=0;reads=0;error_write=0;error_last=0;
 n_cvalid=0;n_cwe=0;n_caddr=0;n_wvalid=0;n_wdata=0;n_wmask=0;
 m_axi_bvalid=0;m_axi_bresp=0;m_axi_rvalid=0;m_axi_rresp=0;m_axi_rdata=0;m_axi_rlast=1;
 for(i=0;i<64;i=i+1) memory[i]=0;
 repeat(3) @(negedge clk);rst=0;
 for(i=0;i<20;i=i+1) begin
  address=(i==19)?23'h7fffff:i;
  for(j=0;j<64;j=j+1) pattern[8*j+:8]=i*13+j;
  if(i%2==0) begin data(pattern,64'h55aa55aa55aa55aa); repeat(2) @(negedge clk);command(1,address);end
  else begin command(1,address);repeat(3) @(negedge clk);data(pattern,64'ha5a5a5a5a5a5a5a5);end
  while(n_wdone!=i+1) @(negedge clk);
  readback(address);
 end
 if(n_err || reads!=20 || writes!=20) $fatal(1,"Transaction count/error");
 error_write=1;command(1,0);data(512'd1,64'hffffffffffffffff);
 wait(n_err);repeat(2) @(negedge clk);
 if(n_cready || n_wready) $fatal(1,"Sticky error accepted new input");
 rst=1;repeat(3) @(negedge clk);writes=0;reads=0;error_write=0;error_last=1;rst=0;
 readback(0);repeat(2) @(negedge clk);
 if(!n_err) $fatal(1,"Missing RLAST not detected");
 done=1;
end
endmodule
module bridge_tb;
reg clk=0;always #5 clk=!clk;
wire done0,done1;
bridge_case #(.BASE(40'h0020000000)) c0(clk,done0);
bridge_case #(.BASE(40'h0040000000)) c1(clk,done1);
initial begin wait(done0 && done1);$display("BRIDGE_PASS");$finish;end
initial begin #1000000;$fatal(1,"Bridge simulation timeout");end
endmodule
'''
    (out/'bridge_tb.sv').write_text(tb,encoding='ascii')
    (out/'bridge_run.tcl').write_text('run all\nquit\n',encoding='ascii')
    commands=[[VIVADO/'xvlog.bat','--sv','--include','input','input/zcu102_slice_axi.sv','bridge_tb.sv'],
              [VIVADO/'xelab.bat','bridge_tb','-s','bridge_sim'],
              [VIVADO/'xsim.bat','bridge_sim','-tclbatch','bridge_run.tcl']]
    results=[]
    for name,cmd in zip(('bridge_compile','bridge_elaborate','bridge_simulate'),commands):
        r=run(cmd,out,name,300);results.append(r)
        if r['exit_code']: raise RuntimeError('Bridge RTL simulation failed: '+name)
    log=(out/'bridge_simulate.log').read_text(encoding='utf-8',errors='replace')
    passed='BRIDGE_PASS' in log and not re.search(r'(?im)^\s*(?:Fatal|Error):',log)
    report=dict(evidence='rtl',passed=passed,scope='new native-to-AXI bridge only; not full core ISA correctness',
                cases='two base windows, last beat boundary, AW/W stalls, native data before/after command, byte masks, B completion, sticky B error and missing RLAST',
                commands=results,source_sha256=sha(out/'input/zcu102_slice_axi.sv'),testbench_sha256=sha(out/'bridge_tb.sv'))
    save(out/'bridge-report.json',report)
    if not passed: raise RuntimeError('Bridge simulation did not pass assertions')
    return report


def build_tcl(out):
    # Reuse the proven path-open workaround, not its old BIST design or build steps.
    old=(ROOT/'boards/zcu102/build_minimal.tcl').read_text(encoding='utf-8')
    prefix=old[:old.index('set rc [catch {')]
    body=r'''
set rc [catch {
 emit version [version]
 if {[version -short] ne "2018.3"} {error "Vivado 2018.3 required"}
 create_project slice_system project -part xczu9eg-ffvb1156-2-e
 set_property board_part xilinx.com:zcu102:part0:3.2 [current_project]
 set_property target_language Verilog [current_project]
 source files.tcl
 add_files $rtl_files
 set_property include_dirs [file join $work input] [current_fileset]
 set_property verilog_define {SYNTHESIS OTPU_FPGA_INIT} [current_fileset]
 update_compile_order -fileset sources_1
 synth_design -rtl -top slice_bd_top -part xczu9eg-ffvb1156-2-e
 emit rtl_check_passed 1
 close_design
 create_bd_design system
 create_bd_cell -type ip -vlnv xilinx.com:ip:zynq_ultra_ps_e:3.2 ps
 apply_bd_automation -rule xilinx.com:bd_rule:zynq_ultra_ps_e -config {apply_board_preset "1"} [get_bd_cells ps]
 set_property -dict [list CONFIG.PSU__USE__M_AXI_GP0 {1} CONFIG.PSU__USE__M_AXI_GP1 {0} \
  CONFIG.PSU__USE__M_AXI_GP2 {0} CONFIG.PSU__MAXIGP0__DATA_WIDTH {32} \
  CONFIG.PSU__USE__S_AXI_GP2 {1} CONFIG.PSU__SAXIGP2__DATA_WIDTH {128} \
  CONFIG.PSU__FPGA_PL0_ENABLE {1} CONFIG.PSU__CRL_APB__PL0_REF_CTRL__FREQMHZ {50} \
  CONFIG.PSU__USE__FABRIC__RST {1} CONFIG.PSU__NUM_FABRIC_RESETS {1} \
  CONFIG.PSU__DDRC__DRAM_WIDTH {16 Bits} CONFIG.PSU__DDRC__DEVICE_CAPACITY {8192 MBits} \
  CONFIG.PSU__DDRC__BG_ADDR_COUNT {1} CONFIG.PSU__DDRC__ROW_ADDR_COUNT {16}] [get_bd_cells ps]
 # Keep complex SV outside BD: 2018.3 module-reference fails silently for this hierarchy.
 set ctl [create_bd_intf_port -mode Master -vlnv xilinx.com:interface:aximm_rtl:1.0 CONTROL]
 set_property -dict [list CONFIG.PROTOCOL {AXI4LITE} CONFIG.ADDR_WIDTH {12} CONFIG.DATA_WIDTH {32}] $ctl
 foreach name {MEM0 MEM1} {
  set port [create_bd_intf_port -mode Slave -vlnv xilinx.com:interface:aximm_rtl:1.0 $name]
  set_property -dict [list CONFIG.PROTOCOL {AXI4} CONFIG.ADDR_WIDTH {40} CONFIG.DATA_WIDTH {512} \
   CONFIG.ID_WIDTH {0} CONFIG.NUM_READ_OUTSTANDING {1} CONFIG.NUM_WRITE_OUTSTANDING {1}] $port
 }
 create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 control_bus
 set_property -dict [list CONFIG.NUM_SI {1} CONFIG.NUM_MI {1}] [get_bd_cells control_bus]
 create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 memory_bus
 set_property -dict [list CONFIG.NUM_SI {2} CONFIG.NUM_MI {1}] [get_bd_cells memory_bus]
 connect_bd_intf_net [get_bd_intf_pins ps/M_AXI_HPM0_FPD] [get_bd_intf_pins control_bus/S00_AXI]
 connect_bd_intf_net [get_bd_intf_pins control_bus/M00_AXI] [get_bd_intf_ports CONTROL]
 connect_bd_intf_net [get_bd_intf_ports MEM0] [get_bd_intf_pins memory_bus/S00_AXI]
 connect_bd_intf_net [get_bd_intf_ports MEM1] [get_bd_intf_pins memory_bus/S01_AXI]
 connect_bd_intf_net [get_bd_intf_pins memory_bus/M00_AXI] [get_bd_intf_pins ps/S_AXI_HP0_FPD]
 create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 reset
 create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant:1.1 locked
 set_property CONFIG.CONST_VAL {1} [get_bd_cells locked]
 connect_bd_net [get_bd_pins locked/dout] [get_bd_pins reset/dcm_locked]
 connect_bd_net [get_bd_pins ps/pl_resetn0] [get_bd_pins reset/ext_reset_in]
 set exported_clock [create_bd_port -dir O -type clk core_clk]
 set_property CONFIG.ASSOCIATED_BUSIF {CONTROL:MEM0:MEM1} $exported_clock
 set_property CONFIG.ASSOCIATED_RESET core_resetn $exported_clock
 set exported_reset [create_bd_port -dir O -type rst core_resetn]
 set_property CONFIG.POLARITY ACTIVE_LOW $exported_reset
 connect_bd_net [get_bd_pins ps/pl_clk0] $exported_clock [get_bd_pins reset/slowest_sync_clk] \
  [get_bd_pins ps/maxihpm0_fpd_aclk] [get_bd_pins ps/saxihp0_fpd_aclk]
 connect_bd_net [get_bd_pins reset/peripheral_aresetn] $exported_reset
 foreach bus {control_bus memory_bus} {
  foreach pin {ACLK S00_ACLK M00_ACLK} {connect_bd_net [get_bd_pins ps/pl_clk0] [get_bd_pins $bus/$pin]}
  foreach pin {ARESETN S00_ARESETN M00_ARESETN} {connect_bd_net [get_bd_pins reset/interconnect_aresetn] [get_bd_pins $bus/$pin]}
 }
 connect_bd_net [get_bd_pins ps/pl_clk0] [get_bd_pins memory_bus/S01_ACLK]
 connect_bd_net [get_bd_pins reset/interconnect_aresetn] [get_bd_pins memory_bus/S01_ARESETN]
 assign_bd_address
 set seg [get_bd_addr_segs -of_objects [get_bd_addr_spaces ps/Data] -filter {NAME =~ *CONTROL*}]
 if {[llength $seg] != 1} {error "Control aperture not unique"}
 set_property range 4K $seg
 set_property offset 0xA0000000 $seg
 emit control_address [get_property OFFSET $seg]
 foreach port {MEM0 MEM1} {
  emit memory_segments.$port [get_bd_addr_segs -of_objects [get_bd_addr_spaces $port]]
 }
 validate_bd_design
 set hz [get_property CONFIG.FREQ_HZ [get_bd_pins ps/pl_clk0]]
 emit core_clock_hz $hz
 if {abs($hz-49995002.5)>1.0} {error "Core clock differs from target"}
 if {[get_property CONFIG.C_EXT_RESET_HIGH [get_bd_cells reset]] != 0} {error "Reset polarity mismatch"}
 save_bd_design
 generate_target all [get_files system.bd]
 set wrapper [make_wrapper -files [get_files system.bd] -top]
 add_files $wrapper
 # Wire the exported BD buses to the real accelerator at an HDL top, never a stub.
 set f [open [lindex $wrapper 0] r];set wrapper_text [read $f];close $f
 set port_matches [regexp -all -inline -line {^\s*(input|output|inout)\s+(\[[^]]+\]\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*;} $wrapper_text]
 set wires "";set bd_connections {};set ports [dict create]
 foreach {whole direction width name} $port_matches {
  append wires "wire $width $name;\n"
  lappend bd_connections ".${name}($name)"
  dict set ports $name $direction
 }
 if {[dict size $ports]<50} {error "Cannot parse generated BD wrapper ports"}
 set slave_fields {awaddr awvalid awready wdata wstrb wvalid wready bresp bvalid bready araddr arvalid arready rdata rresp rvalid rready}
 set master_fields {awaddr awlen awsize awburst awlock awcache awprot awvalid awready wdata wstrb wlast wvalid wready bresp bvalid bready araddr arlen arsize arburst arlock arcache arprot arvalid arready rdata rresp rlast rvalid rready}
 set core_connections {.aclk(core_clk) .aresetn(core_resetn)}
 set used_ports {core_clk core_resetn}
 foreach bus {CONTROL MEM0 MEM1} {
  if {$bus eq "CONTROL"} {set fields $slave_fields;set prefix s_axi} \
  elseif {$bus eq "MEM0"} {set fields $master_fields;set prefix m0_axi} \
  else {set fields $master_fields;set prefix m1_axi}
  foreach field $fields {
   set name ${bus}_${field}
   if {![dict exists $ports $name]} {error "Missing BD signal $name"}
   lappend used_ports $name
   lappend core_connections ".${prefix}_${field}($name)"
  }
 }
 dict for {name direction} $ports {
  if {[lsearch -exact $used_ports $name]<0 && $direction eq "input"} {append wires "assign $name = '0;\n"}
 }
 set f [open system_full.sv w]
 puts $f "module system_full();\n$wires"
 puts $f "system_wrapper u_ps ([join $bd_connections ,]);"
 puts $f "zcu102_slice_axi u_accel ([join $core_connections ,]);\nendmodule"
 close $f
 add_files system_full.sv
 set_property top system_full [current_fileset]
 update_compile_order -fileset sources_1
 emit bd_passed 1
 launch_runs synth_1 -jobs 2
 wait_on_run synth_1
 emit synth_status [get_property STATUS [get_runs synth_1]]
 if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} {error "Synthesis failed"}
 open_run synth_1
 report_utilization -file synthesis_utilization.txt
 report_utilization -hierarchical -file synthesis_hierarchy.txt
 set bb [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]
 emit synthesis_blackboxes $bb
 if {[llength $bb]} {error "Synthesis black boxes"}
 close_design
 launch_runs impl_1 -to_step write_bitstream -jobs 2
 wait_on_run impl_1
 emit impl_status [get_property STATUS [get_runs impl_1]]
 if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} {error "Implementation failed"}
 open_run impl_1
 report_timing_summary -delay_type min_max -report_unconstrained -file timing_summary.txt
 report_utilization -file utilization.txt
 report_utilization -hierarchical -file utilization_hierarchical.txt
 report_drc -file drc.txt
 check_timing -verbose -file check_timing.txt
 set bb [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]
 emit final_blackboxes $bb
 emit uram_used [llength [get_cells -quiet -hier -filter {REF_NAME =~ URAM*}]]
 set setup [get_timing_paths -setup -max_paths 1]
 set hold [get_timing_paths -hold -max_paths 1]
 if {![llength $setup] || ![llength $hold]} {error "Timing unverified"}
 emit setup_slack_ns [get_property SLACK $setup]
 emit hold_slack_ns [get_property SLACK $hold]
 set violations [get_drc_violations -quiet -filter {SEVERITY == Error}]
 emit drc_errors $violations
 if {[llength $bb] || [llength $violations]} {error "Unresolved cells or DRC errors"}
 if {[get_property SLACK $setup]<0 || [get_property SLACK $hold]<0} {error "Timing not closed"}
 if {[llength [get_cells -quiet -hier -filter {REF_NAME =~ URAM*}]]} {error "Unexpected URAM"}
 write_checkpoint routed.dcp
 file copy [get_property DIRECTORY [get_runs impl_1]]/system_full.bit zcu102_d128.bit
 write_hwdef -file zcu102_d128.hwdef
 emit bitstream zcu102_d128.bit
} message options]
if {$rc} {emit error $message; emit errorinfo [dict get $options -errorinfo]}
emit passed [expr {!$rc}]
close $fh
exit $rc
'''
    (out/'build_slice.tcl').write_text(prefix+body,encoding='ascii')


def notes(out, report):
    text='''# Step 8.3b-1 build evidence (not board evidence)

This is a complete D128 single-slice design with original otpu_board control,
trace/counters, collective, slice and native adapter. Two conservative 64-byte
native-to-AXI masters share a 128-bit PS HP0 port. This is not two independent DDR
controllers and not a bandwidth-optimized design. Core clock requested 50 MHz,
board-preset derived 49.9950025 MHz; CORE_KHZ readback metadata rounds to 49995.

Control: physical 0xA0000000, 4 KiB. Logical image 1 GiB, NCH=2, CB=64, CHASH=0.
Channel 0: physical 0x20000000..0x3fffffff; channel 1: 0x40000000..0x5fffffff.
This avoids the PS PMU-reserved final MiB at 0x7ff00000..0x7fffffff.
Logical 64-byte beat number b goes to channel b%2, local beat floor(b/2).
The entire physical 1 GiB aperture MUST be reserved from Linux before later
loading data or running the core; this task neither reserves memory nor writes
to the board. A later driver must split/interleave data and use noncoherent
DMA cache synchronization. Do not use an unreserved /dev/mem buffer under Ubuntu.

PS DDR preset explicitly targets the observed x16 8192Mbit DIMM (BG1/row16).
This bitstream does not configure PS software registers when loaded as an overlay:
the subsequent board step must verify boot firmware/PS clocks/HP settings match.
CALIB is a PS initialization precondition, not a PL PHY readiness measurement.

Model check packs the pinned real INT8 weights and compiles 0/4/127 token positions,
two-token prefill and token step; it never executes the ISA or model.
This first image uses host-provided embedding/RoPE, as the accepted software
baseline does. Device-autonomous decode requires lookup tables and is not claimed.
IMEM_WORDS means 32-bit words, eight per ISA instruction.
The short-context cap=128/rows=2 target is not a long-context performance claim.
No numerical RTL-vs-ISA verification or board inference has happened here.

All commands, revisions, SHA256, test conditions, resource/timing reports and
bit/checkpoint hashes are in report.json and offline/offline.json.
No third_party files, boot media, board, or network settings are modified.
'''
    (out/'build-notes.md').write_text(text,encoding='utf-8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline-worker',type=Path,help=argparse.SUPPRESS)
    parser.add_argument('--prepare-only',action='store_true')
    parser.add_argument('--reuse-prepared',type=Path)
    args=parser.parse_args()
    if args.offline_worker:
        offline(args.offline_worker)
        return 0
    a=helper('slice_adapter','rtl/vivado2018_adapter.py')
    out=Path('D:/workspace/moe_lab/output/zcu102-d128-system')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True,exist_ok=False)
    print('OUTPUT '+str(out),flush=True)
    before=a.manifest(); save(out/'upstream-before.json',before)
    sources=out/'sources';sources.mkdir()
    for name in OWN+['rtl/vivado2018_adapter.py','boards/zcu102/build_minimal.tcl']:
        target=sources/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/name,target)
    report=dict(kind='zcu102-d128-full-system-v1',evidence='implementation-not-board',passed=False,
                git_head=a.git_head(),target_sha256=sha(TARGET),source_sha256={n:sha(ROOT/n) for n in OWN},stages=[])
    try:
        data=out/'offline';data.mkdir()
        if args.reuse_prepared:
            previous=args.reuse_prepared
            prior=json.loads((previous/'report.json').read_text(encoding='utf-8'))
            compiled=json.loads((previous/'offline/offline.json').read_text(encoding='utf-8'))
            from opentpu import target
            current=target.load('configs/zcu102-qwen3-d128.toml')
            if (not compiled['passed'] or compiled['config']!=asdict(target.config(current))
                    or compiled['rtl_parameters']!=target.rtl_params(current)):
                raise ValueError('Prepared compiler/RTL target differs')
            if current.platform['ddr_physical_base']!=0x20000000:
                raise ValueError('Physical bridge aperture differs from target')
            if compiled['asset_lock_sha256']!=sha(ROOT/'configs/qwen3-0.6b-assets.lock.json'):
                raise ValueError('Model lock changed')
            if compiled['image_sha256']!=sha(previous/'offline/qwen3-0.6b-int8.bin'):
                raise ValueError('Prepared packed image hash mismatch')
            if compiled['compiler_function_sha256']!=hashlib.sha256(inspect.getsource(offline).encode()).hexdigest():
                raise ValueError('Offline compiler entry changed; regenerate offline assets')
            if json.loads((previous/'upstream-before.json').read_text(encoding='utf-8'))!=before:
                raise ValueError('Upstream compiler or RTL changed')
            report['offline_reused_from']=str(previous)
            save(data/'offline.json',compiled)
        else:
            worker=out/'offline_worker.py';shutil.copyfile(__file__,worker)
            # The worker's ROOT would otherwise resolve outside the repository.
            body=worker.read_text(encoding='utf-8').replace("ROOT = Path(__file__).resolve().parents[2]",'ROOT = Path('+repr(str(ROOT))+')')
            worker.write_text(body,encoding='utf-8')
            result=run([Path(sys.executable),worker,'--offline-worker',data],out,'offline',1800)
            report['stages'].append(result)
            if result['exit_code']!=0: raise RuntimeError('Offline compile/packing failed')
            compiled=json.loads((data/'offline.json').read_text(encoding='utf-8'))
        report['offline']=compiled
        report['adaptation']=stage(out,compiled)
        build_tcl(out)
        if args.prepare_only:
            report['passed']=True
            report['scope']='Preparation only, no Vivado implementation or board execution'
        else:
            report['bridge_rtl_simulation']=bridge_sim(out)
            result=run([VIVADO/'vivado.bat','-mode','batch','-nojournal','-nolog','-notrace',
                        '-source',out/'build_slice.tcl','-tclargs',out],out,'build',14400)
            report['stages'].append(result)
            values=a.tsv(out/'build.tsv');report['build']=values
            if result['exit_code'] or values.get('passed')!='1': raise RuntimeError('Full-chip build failed; see build.log and build.tsv')
            report['resources']=a.resources(out/'utilization.txt')
            report['timing']=dict(setup_slack_ns=float(values['setup_slack_ns']),hold_slack_ns=float(values['hold_slack_ns']),core_clock_hz=float(values['core_clock_hz']))
            report['artifacts']={n:dict(path=str(out/n),sha256=sha(out/n),bytes=(out/n).stat().st_size) for n in ['zcu102_d128.bit','routed.dcp','zcu102_d128.hwdef','build_slice.tcl','timing_summary.txt','utilization.txt','drc.txt','check_timing.txt']}
            report['passed']=values['uram_used']=='0' and all(report['resources'][k]['used']<=report['resources'][k]['available'] for k in ('lut','ff','bram_tiles','dsp'))
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError,KeyboardInterrupt) as exc:
        report['error']=f'{type(exc).__name__}: {exc}'
    finally:
        after=a.manifest(); save(out/'upstream-after.json',after)
        report['upstream_unchanged']=before==after
        report['passed']=report['passed'] and report['upstream_unchanged']
        notes(out,report);save(out/'report.json',report)
    print(json.dumps(dict(passed=report['passed'],report=str(out/'report.json')),ensure_ascii=False),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())
