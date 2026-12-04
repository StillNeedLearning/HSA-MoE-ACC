"""Step8.3d-2. Dual HP0/1, four ordered reads/channel, routed 100MHz target.

Only generated external copies of the accepted build/runner are specialized.
--prepare / --build are offline. Board actions require a separate root command.
"""
import argparse
import difflib
from datetime import datetime, timezone
from dataclasses import asdict
import hashlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import subprocess
import sys
import tarfile
import time

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[2]
BASE=Path('D:/workspace/moe_lab/output/zcu102-memory-optimization')
SOURCE_FILES=('rtl/zcu102_slice_axi.sv','boards/zcu102/linux_transport.c','boards/zcu102/memory_optimization.py')
BUILD_ID=0xb183d201
INT8=Path('D:/workspace/moe_lab/output/zcu102-qwen3-board/20261127T000245921479Z')
FP4=Path('D:/workspace/moe_lab/output/zcu102-qwen3-fp4-board/20261127T003004133826Z')
OLD_REPORTS={
    'int8':(INT8/'board-evidence/run-20220909T185819394986Z/report.json','cd2c0061119b8a5fd366c0e7853d89ea41d437d45cd4c60877e08c094d9858e9'),
    'fp4':(FP4/'board-evidence/run-20220909T192552726081Z/report.json','09ddf43c8cdaffd6ce05031943f1d0b483853df27cb92fcf99e8e121eb5d74d7')}


def helper(name,path):
    s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(4<<20),b''):h.update(b)
    return h.hexdigest()


def save(path,obj):Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def need(ok,msg):
    if not ok:raise RuntimeError(msg)


def replace(text,old,new,count=1):
    need(text.count(old)==count,'Template anchor count changed: '+old[:100])
    return text.replace(old,new)


def nominal_hz(mhz):return round(mhz*999900.05)


def fixture(B,out):
    # Retain all old directed mask/error/boundary checks, replace only the slave model
    # to allow ordered multiple outstanding reads and add a native response scoreboard.
    ns=dict(B.__dict__);src=inspect.getsource(B.bridge_sim);exec(src[:src.index('    commands=')],ns)
    ns['bridge_sim'](out)
    p=out/'bridge_tb.sv';s=p.read_text()
    s=replace(s,'reg rst;','reg rst;\nwire n_idle;')
    s=replace(s,'dut(.clk(clk),.rst(rst),','dut(.clk(clk),.rst(rst),.n_idle(n_idle),')
    s=replace(s,'reg aw_seen,w_seen,read_pending;','reg aw_seen,w_seen;\ninteger rp,wp,rcount,max_reads,received,issued;\nreg [39:0] rq[0:127];\ninteger due[0:127];\nreg [511:0] expected[0:127];\nreg error_read;\nreg ar_stall,aw_stall,w_stall;\nreg [39:0] ar_hold,aw_hold;\nreg [575:0] w_hold;')
    s=replace(s,'m_axi_arready=(cycle%3==0) && !read_pending;','m_axi_arready=(cycle%3!=0) && rcount<16;')
    s=replace(s,'aw_seen<=0;w_seen<=0;read_pending<=0; b_age<=0;r_age<=0;','aw_seen<=0;w_seen<=0; b_age<=0;r_age<=0;rp<=0;wp<=0;rcount<=0;max_reads<=0;received<=0;issued<=0;ar_stall<=0;aw_stall<=0;w_stall<=0;')
    old='''   ar_addr<=m_axi_araddr;read_pending<=1;r_age<=0;
  end
  if(read_pending && !m_axi_rvalid) begin
   r_age<=r_age+1;
   if(r_age==3) begin m_axi_rvalid<=1;m_axi_rdata<=memory[(ar_addr-BASE)/64%64];m_axi_rlast<=!error_last;end
  end
  if(m_axi_rvalid && m_axi_rready) begin m_axi_rvalid<=0;read_pending<=0;reads<=reads+1; end'''
    new='''   rq[wp%128]<=m_axi_araddr;due[wp%128]<=cycle+30+(cycle%7);wp<=wp+1;
   expected[issued%128]<=memory[(m_axi_araddr-BASE)/64%64];issued<=issued+1;
  end
  if(rcount>0 && !m_axi_rvalid && cycle>=due[rp%128]) begin
   m_axi_rvalid<=1;m_axi_rdata<=memory[(rq[rp%128]-BASE)/64%64];
   m_axi_rlast<=!error_last;m_axi_rresp<=error_read?2:0;
  end
  if(m_axi_rvalid && m_axi_rready) begin m_axi_rvalid<=0;rp<=rp+1;reads<=reads+1;end
  case({m_axi_arvalid&&m_axi_arready,m_axi_rvalid&&m_axi_rready})
   2'b10:begin rcount<=rcount+1;if(rcount+1>max_reads) max_reads<=rcount+1;end
   2'b01:rcount<=rcount-1;
  endcase
  if(n_rvalid) begin
   if(n_rdata!==expected[received%128]) $fatal(1,"Ordered native read scoreboard mismatch");
   received<=received+1;
  end
  if(rcount>4) $fatal(1,"Exceeded four reads");
  if(ar_stall && (!m_axi_arvalid || m_axi_araddr!==ar_hold)) $fatal(1,"AR payload cancelled/changed under stall");
  if(aw_stall && (!m_axi_awvalid || m_axi_awaddr!==aw_hold)) $fatal(1,"AW changed under stall");
  if(w_stall && (!m_axi_wvalid || {m_axi_wstrb,m_axi_wdata}!==w_hold)) $fatal(1,"W changed under stall");
  ar_stall<=m_axi_arvalid&&!m_axi_arready;ar_hold<=m_axi_araddr;
  aw_stall<=m_axi_awvalid&&!m_axi_awready;aw_hold<=m_axi_awaddr;
  w_stall<=m_axi_wvalid&&!m_axi_wready;w_hold<={m_axi_wstrb,m_axi_wdata};'''
    s=replace(s,old,new)
    s=replace(s,'error_write=0;error_last=0;','error_write=0;error_last=0;error_read=0;')
    anchor=' if(n_err || reads!=20 || writes!=20) $fatal(1,"Transaction count/error");'
    more='''
 repeat(2) @(negedge clk);
 // Twenty-four queued reads must reach a peak of exactly four accepted ARs.
 for(i=0;i<24;i=i+1) command(0,i%20);
 while(received<44) @(negedge clk);
 if(max_reads!=4) $fatal(1,"Four-read concurrency not exercised");
 // A write after queued reads and reads after the B response are ordered barriers.
 data(512'hf00d1234,64'h00000000ffffffff);
 for(i=0;i<8;i=i+1) command(0,i);
 command(1,3);
 for(i=0;i<8;i=i+1) command(0,i);
 while(received<60 || n_wdone<21) @(negedge clk);
 repeat(4) @(negedge clk);
 if(!n_idle) $fatal(1,"Bridge not drained");
 $display("FOUR_READS_PASS base=%h peak=%0d responses=%0d",BASE,max_reads,received);
'''
    s=replace(s,anchor,anchor+more)
    # Prior writes count is now 21; injection still checks sticky B error.
    s=replace(s,' done=1;',''' // RRESP failure with multiple reads outstanding must drain accepted AXI work.
 rst=1;repeat(3) @(negedge clk);writes=0;reads=0;error_last=0;error_read=1;rst=0;
 for(i=0;i<4;i=i+1) command(0,i);
 wait(n_err);
 wait(dut.in_flight==0 && !dut.ar_pending);
 repeat(4) @(negedge clk);
 if(n_cready || n_wready) $fatal(1,"Read error was not sticky");
 done=1;''')
    p.write_text(s,encoding='ascii')


def simulate(B,out):
    fixture(B,out);results=[]
    commands=[[B.VIVADO/'xvlog.bat','--sv','--include','input','input/zcu102_slice_axi.sv','bridge_tb.sv'],
              [B.VIVADO/'xelab.bat','bridge_tb','-s','bridge_sim'],
              [B.VIVADO/'xsim.bat','bridge_sim','-tclbatch','bridge_run.tcl']]
    for name,cmd in zip(('bridge_compile','bridge_elaborate','bridge_simulate'),commands):
        result=B.run(cmd,out,name,300);results.append(result);need(result['exit_code']==0,'Bridge simulation tool failed')
    log=(out/'bridge_simulate.log').read_text(errors='replace')
    passed='BRIDGE_PASS' in log and log.count('FOUR_READS_PASS')==2 and not re.search(r'(?im)^\s*(Fatal|Error):',log)
    report={'passed':passed,'evidence':'rtl','scope':'two channel bases, four reads, order, write barriers, byte masks, AR/AW/W backpressure stability, boundary address, B/R errors, missing RLAST, accepted-read drain',
            'stages':results,'rtl_sha256':sha(out/'input/zcu102_slice_axi.sv'),'fixture_sha256':sha(out/'bridge_tb.sv')}
    save(out/'bridge-report.json',report);need(passed,'Bridge assertions failed');return report


def platform_tcl(B,out,mhz):
    B.build_tcl(out);p=out/'build_slice.tcl';s=p.read_text()
    s=replace(s,'CONFIG.PSU__SAXIGP2__DATA_WIDTH {128}', 'CONFIG.PSU__SAXIGP2__DATA_WIDTH {128} CONFIG.PSU__USE__S_AXI_GP3 {1} CONFIG.PSU__SAXIGP3__DATA_WIDTH {128}')
    s=replace(s,'FREQMHZ {50}',f'FREQMHZ {{{mhz}}}')
    s=replace(s,'CONFIG.NUM_READ_OUTSTANDING {1}', 'CONFIG.NUM_READ_OUTSTANDING {4}')
    s=replace(s,'[list CONFIG.NUM_SI {2} CONFIG.NUM_MI {1}] [get_bd_cells memory_bus]',
        '[list CONFIG.NUM_SI {1} CONFIG.NUM_MI {1}] [get_bd_cells memory_bus]\n create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 memory_bus1\n set_property -dict [list CONFIG.NUM_SI {1} CONFIG.NUM_MI {1}] [get_bd_cells memory_bus1]\n # 1x1 interconnect acceptance/issuing are read-only; propagated from MEM NUM_READ_OUTSTANDING=4.')
    s=replace(s,'[get_bd_intf_ports MEM1] [get_bd_intf_pins memory_bus/S01_AXI]','[get_bd_intf_ports MEM1] [get_bd_intf_pins memory_bus1/S00_AXI]')
    s=replace(s,'[get_bd_intf_pins memory_bus/M00_AXI] [get_bd_intf_pins ps/S_AXI_HP0_FPD]',
        '[get_bd_intf_pins memory_bus/M00_AXI] [get_bd_intf_pins ps/S_AXI_HP0_FPD]\n connect_bd_intf_net [get_bd_intf_pins memory_bus1/M00_AXI] [get_bd_intf_pins ps/S_AXI_HP1_FPD]')
    s=replace(s,'[get_bd_pins ps/maxihpm0_fpd_aclk] [get_bd_pins ps/saxihp0_fpd_aclk]',
        '[get_bd_pins ps/maxihpm0_fpd_aclk] [get_bd_pins ps/saxihp0_fpd_aclk] [get_bd_pins ps/saxihp1_fpd_aclk]')
    s=replace(s,'foreach bus {control_bus memory_bus}', 'foreach bus {control_bus memory_bus memory_bus1}')
    s=replace(s,' connect_bd_net [get_bd_pins ps/pl_clk0] [get_bd_pins memory_bus/S01_ACLK]\n','')
    s=replace(s,' connect_bd_net [get_bd_pins reset/interconnect_aresetn] [get_bd_pins memory_bus/S01_ARESETN]\n','')
    s=replace(s,'abs($hz-49995002.5)',f'abs($hz-{nominal_hz(mhz)})')
    p.write_text(s,encoding='ascii')


def prepare(mhz):
    os.chdir(ROOT);B=helper('slice_build',ROOT/'boards/zcu102/build_slice.py')
    out=BASE/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ');out.mkdir(parents=True,exist_ok=False)
    need(str(out).isascii() and ROOT not in out.resolve().parents,'External ASCII output required')
    before=B.helper('upstream_adapter','rtl/vivado2018_adapter.py').manifest();save(out/'upstream-before.json',before)
    sources=out/'sources';sources.mkdir()
    for n in SOURCE_FILES:
        p=sources/n;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/n,p)
    compiled=json.loads(Path('D:/workspace/moe_lab/output/zcu102-d128-system/20261126T131630687651Z/offline/offline.json').read_text())
    # Same ISA architecture and locked weights; only board clock/topology/bridge change.
    from opentpu import target
    need(compiled['config']==asdict(target.config('configs/zcu102-qwen3-d128.toml')),'ISA architecture changed')
    adaptation=B.stage(out,compiled)
    hz=nominal_hz(mhz);params=out/'input/board_params.vh';s=params.read_text()
    s=replace(s,'.BUILD_ID(32\'hb183b001)',".BUILD_ID(32'hb183d201)")
    s=replace(s,'.CORE_KHZ(49995)',f'.CORE_KHZ({round(hz/1000)})')
    s=replace(s,'.CORE_KHZ1(49995)',f'.CORE_KHZ1({round(hz/1000)})');params.write_text(s,encoding='ascii')
    p=out/'input/slice_bd_top.v';s=p.read_text().replace('49995002',str(hz)).replace('NUM_READ_OUTSTANDING 1','NUM_READ_OUTSTANDING 4');p.write_text(s,encoding='ascii')
    platform_tcl(B,out,mhz)
    report={'passed':False,'kind':'zcu102-memory-optimization-preparation','evidence':'preparation-not-board','target_mhz':mhz,
        'nominal_clock_hz':hz,'build_id':BUILD_ID,'architecture_hash':3374276054,'topology':'native channels 0/1 -> separate HP0/HP1, one shared PS DDR',
        'read_outstanding_per_channel':4,'write_outstanding_per_channel':1,'adaptation':adaptation,'source_sha256':{n:sha(ROOT/n) for n in SOURCE_FILES}}
    try:report['simulation']=simulate(B,out);report['passed']=True
    except Exception as exc:report['error']=f'{type(exc).__name__}: {exc}'
    report['upstream_unchanged']=before==B.helper('after_adapter','rtl/vivado2018_adapter.py').manifest()
    report['passed']=report['passed'] and report['upstream_unchanged'];save(out/'prepared.json',report)
    print(json.dumps({'passed':report['passed'],'prepared':str(out)},ensure_ascii=False),flush=True)
    return 0 if report['passed'] else 1


def build(folder):
    B=helper('slice_build',ROOT/'boards/zcu102/build_slice.py');A=B.helper('adapter','rtl/vivado2018_adapter.py')
    p=json.loads((folder/'prepared.json').read_text());need(p['passed'] and p['simulation']['passed'],'Passing bridge simulation required')
    need(not (folder/'implementation.json').exists(),'Never overwrite an implementation result')
    need(sha(folder/'input/zcu102_slice_axi.sv')==p['simulation']['rtl_sha256'],'Simulated RTL changed')
    report={'passed':False,'evidence':'implementation-not-board','prepared':str(folder),'profile':p}
    try:
        result=B.run([B.VIVADO/'vivado.bat','-mode','batch','-nojournal','-nolog','-notrace','-source',folder/'build_slice.tcl','-tclargs',folder],folder,'implementation',14400)
        report['process']=result;v=A.tsv(folder/'build.tsv');report['build']=v
        need(result['exit_code']==0 and v.get('passed')=='1','Vivado build failed')
        report['timing']={'setup_slack_ns':float(v['setup_slack_ns']),'hold_slack_ns':float(v['hold_slack_ns']),'core_clock_hz':float(v['core_clock_hz'])}
        report['resources']=A.resources(folder/'utilization.txt')
        # Check the generated downstream interfaces, not just requested Tcl values.
        import xml.etree.ElementTree as ET
        widths={}
        for ch in (0,1):
            xci=folder/f'project/slice_system.srcs/sources_1/bd/system/ip/system_auto_ds_{ch}/system_auto_ds_{ch}.xci'
            values={next(iter(e.attrib.values())):e.text for e in ET.parse(xci).iter() if e.tag.endswith('configurableElementValue') and e.attrib}
            widths[str(ch)]={side:values[f'BUSIFPARAM_VALUE.{side}.NUM_READ_OUTSTANDING'] for side in ('S_AXI','M_AXI')}
            need(all(v=='4' for v in widths[str(ch)].values()),'Downstream read concurrency differs')
        report['generated_read_outstanding']=widths
        report['critical_warnings']=sorted(set(re.findall(r'(?m)^CRITICAL WARNING:.*',(folder/'implementation.log').read_text(errors='replace'))))
        need(v['uram_used']=='0' and not v['final_blackboxes'] and not v['drc_errors'],'Unexpected URAM/blackboxes/DRC errors')
        report['artifacts']={n:{'sha256':sha(folder/n),'bytes':(folder/n).stat().st_size} for n in ('zcu102_d128.bit','routed.dcp','zcu102_d128.hwdef','timing_summary.txt','utilization.txt','drc.txt','check_timing.txt','build_slice.tcl')}
        report['passed']=True
    except Exception as exc:report['error']=f'{type(exc).__name__}: {exc}'
    report['upstream_unchanged']=json.loads((folder/'upstream-before.json').read_text())==A.manifest();report['passed'] &= report['upstream_unchanged']
    save(folder/'implementation.json',report);print(json.dumps({'passed':report['passed'],'report':str(folder/'implementation.json')}),flush=True)
    return 0 if report['passed'] else 1


def command(args,cwd=None):
    p=subprocess.run(list(map(str,args)),cwd=cwd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=900)
    need(p.returncode==0,f'Command failed {p.returncode}: {args[0]}\n{p.stdout[-3000:]}\n{p.stderr[-2000:]}')
    return p.stdout


def runner_source(bit_sha,core_khz):
    s=(ROOT/'boards/zcu102/qwen3_board.py').read_text(encoding='utf-8')
    s=replace(s,"99d974297a306b5f3b242d299e82c57ca75c2b8e183662df95044fd7502adebc",bit_sha)
    s=replace(s,"identity['build_id']==0xb183b001","identity['build_id']==0xb183d201")
    s=replace(s,"identity['core_khz']==49995",f"identity['core_khz']=={core_khz}")
    s=replace(s,'        if st&mask==wanted:return st',
        '        if st&mask==wanted:\n            if mask in (4,8) and t.meta(7)&0xffff0303!=0x4d320003:\n                time.sleep(.001);continue\n            return st')
    anchor="    if m['config']['quantization']=='fp4':\n        caps=t.reg(64)"
    s=replace(s,anchor,"    identity.update(hp1_read_width=t.meta(5),hp1_write_width=t.meta(6),bridge_status=t.meta(7),optimized=t.meta(8))\n    need(identity['hp1_read_width']==identity['hp1_write_width']==0 and identity['optimized']==1 and\n         identity['bridge_status']&0xffff0303==0x4d320003,'Dual HP/drained bridge check failed')\n"+anchor)
    s=replace(s,"'implementation_id':'qwen3-d128-linux-int8-v1'","'implementation_id':'qwen3-d128-linux-dualhp-fourread-v1'")
    s=replace(s,"'head_format':'int8'},","'head_format':'int8','HP_ports':2,'read_outstanding_per_channel':4},")
    s=replace(s,"'Legacy identifier names the shared D128 board execution path; actual quantization is condition.quantization'","'Dual HP0/HP1 and four ordered reads/channel; clock independently recorded from clk_get_rate'")
    s=replace(s,'Linux clk_get_rate, not oscillator calibration','Linux clk_get_rate runtime rate, not oscillator calibration; CORE_KHZ is the static routed ceiling and is not used for 50MHz latency conversion')
    return s


def audit_generated(folder):
    import xml.etree.ElementTree as ET
    bd=folder/'project/slice_system.srcs/sources_1/bd/system'
    d=json.loads((bd/'system.bd').read_text())['design'];ps=d['components']['ps']['parameters']
    need(ps['PSU__USE__S_AXI_GP3']['value']=='1' and ps['PSU__SAXIGP3__DATA_WIDTH']['value']=='128','HP1 not enabled at 128 bits')
    result={'passed':True,'HP_ports':2,'read_outstanding':{},'files':{}}
    timing=(folder/'check_timing.txt').read_text(errors='replace')
    findings=re.findall(r'There are (\d+) [^\n]+',timing)
    need(len(findings)>=16 and all(int(x)==0 for x in findings),'Incomplete clock/constraint coverage or timing loops; review check_timing')
    need('All user specified timing constraints are met.' in (folder/'timing_summary.txt').read_text(errors='replace'),'Setup/hold/pulse-width timing not all met')
    result['timing_coverage_zero_findings']=len(findings)
    for ch in (0,1):
        need(d['interface_ports']['MEM'+str(ch)]['parameters']['NUM_READ_OUTSTANDING']['value']=='4','Native interface concurrency mismatch')
        xci=bd/f'ip/system_auto_ds_{ch}/system_auto_ds_{ch}.xci'
        values={next(iter(e.attrib.values())):e.text for e in ET.parse(xci).iter() if e.tag.endswith('configurableElementValue') and e.attrib}
        v={side:values[f'BUSIFPARAM_VALUE.{side}.NUM_READ_OUTSTANDING'] for side in ('S_AXI','M_AXI')}
        need(all(n=='4' for n in v.values()),'Width converter concurrency mismatch')
        result['read_outstanding'][str(ch)]=v;result['files'][str(xci.relative_to(folder))]=sha(xci)
    handoff=(bd/'hw_handoff/system_bd.tcl').read_text()
    for ch in (0,1):need(f'ps/SAXIGP{ch+2}/HP{ch}_DDR_LOW' in handoff,'Wrong DDR destination')
    result['files'][str((bd/'system.bd').relative_to(folder))]=sha(bd/'system.bd')
    result['critical_warnings']=sorted(set(re.findall(r'(?m)^CRITICAL WARNING:.*',(folder/'implementation.log').read_text(errors='replace'))))
    def drc_summary(path):
        return {rule:{'severity':level,'count':int(count)} for rule,level,count in
            re.findall(r'(?m)^\|\s*([A-Z0-9]+-\d+)\s*\|\s*(Warning|Advisory|Error)\s*\|.*\|\s*(\d+)\s*\|\s*$',path.read_text(errors='replace'))}
    result['drc_rule_summary']=drc_summary(folder/'drc.txt')
    result['drc_rule_counts_match_old_baseline']=result['drc_rule_summary']==drc_summary(Path('D:/workspace/moe_lab/output/zcu102-d128-system/20261126T132712047334Z/drc.txt'))
    result['warning_note']='First build attempted read-only 1x1 acceptance/issuing properties; actual downstream values above are propagated from MEM=4. Later generator removes those ineffective assignments.'
    return result


def stage_board(folder):
    """Prepare/compile only; does not use sudo, reprogram or touch the device."""
    impl=json.loads((folder/'implementation.json').read_text());need(impl['passed'],'Passing implementation required')
    out=BASE/('board-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'));out.mkdir()
    audit=audit_generated(folder);save(out/'generated-hardware-audit.json',audit)
    need(sha(ROOT/'rtl/zcu102_slice_axi.sv')==sha(folder/'input/zcu102_slice_axi.sv'),'Current RTL differs from simulated/routed source')
    previous={SOURCE_FILES[0]:Path('D:/workspace/moe_lab/output/zcu102-d128-system/20261126T132712047334Z/sources/rtl/zcu102_slice_axi.sv'),
        SOURCE_FILES[1]:Path('D:/workspace/moe_lab/output/zcu102-linux-selftest/20261126T163433896525Z/payload/linux_transport.c')}
    patches=[]
    for n in SOURCE_FILES:
        dst=out/'sources'/n;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/n,dst)
        old=previous[n].read_text().splitlines(keepends=True) if n in previous else []
        patches.extend(difflib.unified_diff(old,(ROOT/n).read_text().splitlines(keepends=True),fromfile='before/'+n,tofile='after/'+n))
    (out/'source-diff.patch').write_text(''.join(patches),encoding='utf-8')
    payload=out/'payload';payload.mkdir();mhz=impl['profile']['target_mhz'];bit_sha=sha(folder/'zcu102_d128.bit')
    need(bit_sha==impl['artifacts']['zcu102_d128.bit']['sha256'],'Routed bitstream changed')
    shutil.copyfile(folder/'zcu102_d128.bit',payload/'zcu102_d128.bit')
    shutil.copyfile(Path(__file__),payload/'memory_optimization.py')
    driver=(ROOT/'boards/zcu102/linux_transport.c').read_text()
    driver=replace(driver,'#define OPT_MAX_CLOCK 100000000U',f'#define OPT_MAX_CLOCK {mhz*1000000}U')
    (payload/'linux_transport.c').write_text(driver,encoding='utf-8')
    (payload/'Makefile').write_text('obj-m += linux_transport.o\nall:\n\t$(MAKE) -C /lib/modules/$(shell uname -r)/build M=$(CURDIR) modules\n',encoding='ascii')
    (payload/'bitstream.bif').write_text('all: { zcu102_d128.bit }\n',encoding='ascii')
    micro=Path('D:/workspace/moe_lab/output/zcu102-linux-selftest/20261126T163433896525Z/payload')
    accepted_micro=json.loads((micro/'manifest.json').read_text());subset={'kind':'accepted-isa-fixture-subset','source_manifest_sha256':sha(micro/'manifest.json'),'cases':accepted_micro['cases'],'files':{}}
    (payload/'micro').mkdir()
    for case in accepted_micro['cases']:
        for suffix in ('-input.bin','-golden.bin'):
            n=case['name']+suffix;need(sha(micro/n)==accepted_micro['files'][n],'Accepted micro fixture changed')
            shutil.copyfile(micro/n,payload/'micro'/n);subset['files'][n]=sha(micro/n)
    save(payload/'micro/manifest.json',subset)
    for fmt,base in [('int8',INT8),('fp4',FP4)]:
        original=json.loads((base/'payload/manifest.json').read_text())
        for n,h in original['files'].items():need(sha(base/'payload'/n)==h,'Accepted payload changed: '+n)
        oldpath,oldsha=OLD_REPORTS[fmt];need(sha(oldpath)==oldsha,'Accepted board report changed')
        old=json.loads(oldpath.read_text())
        need(len(original['reference']['cases'])==len(old['positions'])==8,'Expected eight accepted token positions')
        need(original['config']['prompt_token_ids']==old['condition']['workload']['prompt_token_ids'] and
             original['reference']['image_sha256']==old['provenance']['image_sha256'],'Workload/image differs from accepted board run')
        for case,pos in zip(original['reference']['cases'],old['positions']):
            need(case['position']==pos['position'] and sha(base/'payload'/case['golden'])==pos['actual_sha256'],'ISA/accepted-board fixture identity mismatch')
        dst=payload/fmt;shutil.copytree(base/'payload',dst)
        for name in ('linux_transport.ko','zcu102_d128.bit.bin'):
            (dst/name).unlink(missing_ok=True)
        (dst/'qwen3_board.py').write_text(runner_source(bit_sha,round(impl['profile']['nominal_clock_hz']/1000)),encoding='utf-8')
        m=json.loads((dst/'manifest.json').read_text());m['config']['reuse_loaded_hardware']=True;m['bitstream_sha256']=bit_sha
        save(dst/'config.json',m['config'])
        transfer=json.loads((dst/'model-transfer.json').read_text())
        save(dst/'model-transfer.json',{'reused_verified_model_cache':True,'new_model_transfer_bytes':0,'original_transfer':transfer})
        # Compiled module hash is added on the board before freezing the manifests.
        m['files']={p.name:sha(p) for p in sorted(dst.iterdir()) if p.is_file() and p.name!='manifest.json'}
        save(dst/'manifest.json',m)
    profile={'passed':True,'kind':'optimized-board-package','routed_mhz':mhz,'build_id':BUILD_ID,'bit_sha256':bit_sha,
        'implementation':impl,'files':{str(p.relative_to(payload)).replace('\\','/'):sha(p) for p in payload.rglob('*') if p.is_file()}}
    save(payload/'package.json',profile)
    remote='/home/ubuntu/opentpu-memory/'+out.name;ssh=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','ubuntu@192.168.2.99']
    archive=out/'payload.tar'
    with tarfile.open(archive,'w') as t:
        for p in payload.iterdir():t.add(p,arcname=p.name)
    command(ssh+['mkdir -p '+shlex.quote(remote)])
    start=time.monotonic();command(['scp','-o','BatchMode=yes','-o','ConnectTimeout=10',archive,'ubuntu@192.168.2.99:'+remote+'/payload.tar']);upload_seconds=time.monotonic()-start
    log=command(ssh+['cd '+shlex.quote(remote)+' && tar xf payload.tar && make -j2 && bootgen -image bitstream.bif -arch zynqmp -process_bitstream bin -w on && python3 memory_optimization.py --seal .'])
    (out/'remote-compile.log').write_text(log,encoding='utf-8')
    command(['scp','-o','BatchMode=yes','ubuntu@192.168.2.99:'+remote+'/sealed.json',out/'sealed.json'])
    save(out/'staging.json',{'passed':True,'remote':remote,'implementation':str(folder/'implementation.json'),'root_command':'sudo python3 memory_optimization.py --run-batch .',
        'sealed_sha256':sha(out/'sealed.json'),'hardware_fixture_payload_upload':{'bytes':archive.stat().st_size,'seconds':upload_seconds,'model_transfer_bytes':0},'PL_started':False})
    print(json.dumps({'passed':True,'staging':str(out),'remote':remote}),flush=True)
    return 0


def seal(folder):
    need(not (folder/'sealed.json').exists(),'Do not overwrite a sealed preparation')
    p=json.loads((folder/'package.json').read_text())
    for n,h in p['files'].items():need(sha(folder/n)==h,'Package source changed: '+n)
    need(sha(folder/'zcu102_d128.bit')==p['bit_sha256'],'Wrong bitstream')
    p['module_vermagic']=command(['modinfo','-F','vermagic',folder/'linux_transport.ko']).strip()
    p['module_srcversion']=command(['modinfo','-F','srcversion',folder/'linux_transport.ko']).strip()
    need(p['module_vermagic'].startswith(os.uname().release+' '),'Compiled module kernel mismatch')
    for fmt in ('int8','fp4'):
        dst=folder/fmt;shutil.copyfile(folder/'linux_transport.ko',dst/'linux_transport.ko')
        m=json.loads((dst/'manifest.json').read_text())
        for n,h in m['files'].items():need(sha(dst/n)==h,'Changed model fixture: '+n)
        m['files']['linux_transport.ko']=sha(dst/'linux_transport.ko');save(dst/'manifest.json',m)
        image=Path(m['remote_model_image']);need(sha(image)==m['reference']['image_sha256'],'Cached model changed')
    p['sealed_files']={str(x.relative_to(folder)).replace('\\','/'):sha(x) for x in folder.rglob('*') if x.is_file() and x.name not in ('payload.tar','package.json','sealed.json')}
    save(folder/'sealed.json',p)
    print(json.dumps({'passed':True,'stage':'compiled-and-sealed-no-hardware-access','module_sha256':sha(folder/'linux_transport.ko')}),flush=True)
    return 0


def drain(L):
    """An exclusive fd proves no other user is active; refuse unload on any error."""
    t=L.Transport()
    try:
        old=t.reg(72)==0xb183b001
        need(old or t.reg(72)==BUILD_ID,'Unknown loaded implementation')
        status=t.reg(12)
        need(not status&0x316 and (not status&128 or status&1),'Active/erroring LOAD or RUN; refusing unload/clock switch')
        t.write(8,0);deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            status=t.reg(12);need(not status&0x312,'Cannot unload an errored bridge')
            if status&8 and (old or t.meta(7)&0xffff0303==0x4d320003):break
            time.sleep(.001)
        else:raise RuntimeError('Bridge did not drain; refusing unload/reset/clock-off')
        return {'status':status,'build_id':t.reg(72),'bridge_status':None if old else t.meta(7)}
    finally:t.close()


def microtest(folder,L,runout):
    """Accepted Step8.3c-1 simulator fixtures, full output image plus guards."""
    m=json.loads((folder/'micro/manifest.json').read_text());Q=helper('qr_micro',folder/'int8/qwen3_board.py')
    t=L.Transport();rows=[]
    try:
        boot=L.reservation()['boot_id']
        for case in m['cases']:
            for rep in range(2):
                name=case['name'];image=(folder/'micro'/(name+'-input.bin')).read_bytes();golden=(folder/'micro'/(name+'-golden.bin')).read_bytes()
                t.write(8,0);Q.wait(t,8,8,5);Q.write_exact(t,image,0)
                need(os.pread(t.fd,len(image),0)==image,'Micro input DDR mismatch')
                t.write(16,12288);t.write(20,case['instructions']);t.write(8,2);Q.wait(t,4,0,5);t.write(8,4)
                before=t.snap(boot);t.write(8,1);Q.wait(t,1,1,10);Q.wait(t,8,8,5)
                cycles=t.reg(24)|(t.reg(28)<<32);after=t.snap(boot);actual=os.pread(t.fd,len(image),0)
                icount=t.reg(32)
                (runout/f'{name}-{rep}.bin').write_bytes(actual)
                rows.append({'name':name,'repetition':rep,'cycles':cycles,'icount':icount,'bitwise_equal':actual==golden,'before':before,'after':after})
                save(runout/'micro.json',{'passed':False,'cases':rows})
                need(actual==golden and icount==case['dynamic_instructions'] and cycles>0 and after['values']['RUNNING']-before['values']['RUNNING']==cycles,'Micro bitwise/counter mismatch')
                t.write(8,0);Q.wait(t,8,8,5)
        need(t.meta(7)&0xffff0303==0x4d320003,'Bridge not drained after microtests')
    finally:t.close()
    save(runout/'micro.json',{'passed':True,'evidence':'board','cases':rows})


def run_batch(folder):
    """Root-only board action. One routed bit, two clock requests, both formats."""
    need(os.geteuid()==0,'Run with sudo on the board')
    need(not list(folder.glob('batch-*')),'This package already has a hardware attempt; stage a fresh timestamped package for another attempt')
    p=json.loads((folder/'sealed.json').read_text())
    for n,h in p['sealed_files'].items():need(sha(folder/n)==h,'Sealed asset changed: '+n)
    L=helper('linux_accepted',folder/'int8/linux_selftest.py');reserved=L.reservation()
    out=folder/('batch-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'));out.mkdir()
    report={'passed':False,'evidence':'board','reservation':reserved,'profiles':[]};loaded=False
    try:
        if Path('/sys/module/linux_transport').exists():
            prior=Path('/sys/module/linux_transport/srcversion').read_text().strip()
            need(prior in ('A4B2DA3BBE7AF88BC88E5AC',p['module_srcversion']),'Unknown currently loaded driver; refusing replacement')
            report['prior_module_srcversion']=prior
            report['prior_drain']=drain(L);command(['rmmod','linux_transport'])
        binary=folder/'zcu102_d128.bit.bin';name='opentpu-d2-'+sha(binary)[:16]+'.bin';fw=Path('/lib/firmware')/name
        if fw.exists():need(sha(fw)==sha(binary),'Firmware collision')
        else:shutil.copyfile(binary,fw)
        manager=Path('/sys/class/fpga_manager/fpga0');(manager/'flags').write_text('0');(manager/'firmware').write_text(name)
        need((manager/'state').read_text().strip()=='operating','FPGA manager failed')
        for mhz in (50,p['routed_mhz']):
            if loaded:report['profiles'][-1]['drain_before_clock_switch']=drain(L);command(['rmmod','linux_transport']);loaded=False
            command(['insmod',folder/'linux_transport.ko','optimized=1','clock_hz='+str(mhz*1000000)]);loaded=True
            need(Path('/dev/otpu_linux').exists(),'Driver probe failed; inspect kernel-filtered.log')
            row={'requested_mhz':mhz,'reports':{}};report['profiles'].append(row);profile=out/str(mhz);profile.mkdir()
            microtest(folder,L,profile)
            print(f'Microtests passed at {mhz}MHz; beginning INT8/FP4',flush=True)
            for fmt in ('int8','fp4'):
                Q=helper('runner_'+fmt,folder/fmt/'qwen3_board.py')
                before=set((folder/fmt).glob('run-*'));need(Q.run_board(folder/fmt)==0,'Qwen inference failed')
                added=set((folder/fmt).glob('run-*'))-before;need(len(added)==1,'Ambiguous output directory')
                result=added.pop();r=json.loads((result/'report.json').read_text());need(r['passed'],'Qwen report failed')
                row['reports'][fmt]=str(result.relative_to(folder));save(out/'report.json',report)
            row['drained']=drain(L)
        report['passed']=True
    except Exception as exc:report['error']=f'{type(exc).__name__}: {exc}';print('FAILED:',report['error'],flush=True)
    finally:
        d=subprocess.run(['dmesg'],capture_output=True,text=True)
        (out/'kernel-filtered.log').write_text('\n'.join(x for x in d.stdout.splitlines() if re.search(r'otpu_linux|opentpu|fpga_manager|AFI',x,re.I))+'\n')
        report['Linux_boot_id_after']=Path('/proc/sys/kernel/random/boot_id').read_text().strip();save(out/'report.json',report)
    print(json.dumps({'passed':report['passed'],'report':str(out/'report.json')}),flush=True)
    return 0 if report['passed'] else 1


def metrics(r):
    runs=r['samples'][0]['pl_runs'];hz=r['condition']['clock_khz']*1000
    counters={k:sum(x['counters']['after']['values'][k]-x['counters']['before']['values'][k] for x in runs)
        for k in runs[0]['counters']['after']['values']}
    phases={phase:{'runs':len(rows),'cycles':sum(x['cycles'] for x in rows),
        'device_ms':sum(x['cycles'] for x in rows)*1000/hz,
        'device_ms_mean':sum(x['cycles'] for x in rows)*1000/hz/len(rows)} for phase in ('prefill','decode')
        for rows in [[x for x in runs if x['phase']==phase]]}
    seconds=sum(x['cycles'] for x in runs)/hz
    return {'clock_hz':hz,'phases':phases,'device_seconds':seconds,'counters':counters,
        'DDR_read_bytes':counters['DRAM_RD']*64,'DDR_write_bytes':counters['DRAM_WR']*64,
        'DDR_read_window_MBps':counters['DRAM_RD']*64/seconds/1e6,
        'activity_fraction_RUNNING':{k:counters[k]/counters['RUNNING'] for k in ('MXU_BUSY','MXU_MAC','VPU_BUSY','QNT_BUSY','DMA_BUSY','TMEM_DENY','DRAM_WAIT','MXU_STARVE')},
        'MXU_starve_share':counters['MXU_STARVE']/counters['RUNNING'],
        'model_load':r['model_load'],'generated_token_ids':r['generated_token_ids']}


def collect(staging):
    """Preserve raw evidence and compare only explicitly declared variables."""
    stage=json.loads((staging/'staging.json').read_text());remote=stage['remote'];need(re.fullmatch(r'/home/ubuntu/opentpu-memory/board-[0-9TZ]+',remote),'Unexpected remote path')
    ssh=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','ubuntu@192.168.2.99']
    name='evidence-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ');archive=name+'.tar'
    command(ssh+['cd '+remote+' && test ! -e '+archive+' && tar cf '+archive+' batch-* int8/run-* fp4/run-* sealed.json'])
    out=staging/name;out.mkdir()
    command(['scp','-o','BatchMode=yes','ubuntu@192.168.2.99:'+remote+'/'+archive,out/'evidence.tar'])
    with tarfile.open(out/'evidence.tar') as t:
        for x in t.getmembers():
            need(not Path(x.name).is_absolute() and '..' not in Path(x.name).parts and not x.issym() and not x.islnk(),'Unsafe evidence archive')
        t.extractall(out/'raw')
    need(sha(out/'raw/sealed.json')==stage['sealed_sha256'],'Sealed package metadata changed after preparation')
    sealed=json.loads((out/'raw/sealed.json').read_text())
    batches=list((out/'raw').glob('batch-*/report.json'));need(len(batches)==1,'Expected one batch; keep evidence and review')
    batch=json.loads(batches[0].read_text());need(batch['passed'],'Board batch failed; raw evidence preserved')
    tool=ROOT/'tools/observability_report.py';allreports={};results={};comparisons=[];micro_verified=0
    for profile in batch['profiles']:
        mhz=profile['requested_mhz'];micro=batches[0].parent/str(mhz)/'micro.json';need(json.loads(micro.read_text())['passed'],'Microtests failed')
        for case in json.loads((staging/'payload/micro/manifest.json').read_text())['cases']:
            for rep in range(2):
                need(sha(micro.parent/f"{case['name']}-{rep}.bin")==case['golden_sha256'],'Independent microtest image verification failed');micro_verified+=1
        for fmt,rel in profile['reports'].items():
            path=out/'raw'/rel/'report.json';r=json.loads(path.read_text());need(r['passed'] and all(x['logits_bitwise_equal'] for x in r['positions']),'Logits mismatch')
            need(r['provenance']['bitstream_sha256']==sealed['bit_sha256'] and
                 r['provenance']['module_sha256']==sealed['sealed_files']['linux_transport.ko'],'Executed hardware provenance mismatch')
            original=json.loads(((INT8 if fmt=='int8' else FP4)/'payload/manifest.json').read_text())
            need(len(r['positions'])==len(original['reference']['cases'])==8,'Missing positions')
            for pos,case in zip(r['positions'],original['reference']['cases']):
                actual=path.parent/f"position-{pos['position']}-actual.bin"
                golden=(INT8 if fmt=='int8' else FP4)/'payload'/case['golden']
                need(pos['position']==case['position'] and actual.stat().st_size==case['logits_bytes'] and
                     sha(actual)==pos['actual_sha256']==sha(golden),'Independent PC raw logits verification failed')
            key=f'{fmt}-{mhz}';allreports[key]=(path,r);results[key]=metrics(r)
            command([sys.executable,tool,path,'--output',out/('formal-'+key)])
    def compare(label,left,right,vary):
        dst=out/label;args=[sys.executable,tool,left,right,'--output',dst]
        for v in vary:args.extend(['--vary',v])
        command(args);comparisons.append({'name':label,'vary':vary,'exit_code':0,'report':str(dst/'report.json')})
    target=batch['profiles'][-1]['requested_mhz']
    for fmt in ('int8','fp4'):
        oldpath,oldsha=OLD_REPORTS[fmt];need(sha(oldpath)==oldsha,'Old baseline changed');old=json.loads(oldpath.read_text());results[fmt+'-old']=metrics(old)
        compare('compare-'+fmt+'-memory',oldpath,allreports[fmt+'-50'][0],['implementation_id','architecture'])
        compare('compare-'+fmt+'-clock',allreports[fmt+'-50'][0],allreports[f'{fmt}-{target}'][0],['clock_khz'])
        compare('compare-'+fmt+'-combined',oldpath,allreports[f'{fmt}-{target}'][0],['implementation_id','architecture','clock_khz'])
        oldm=results[fmt+'-old']
        for clock in (50,target):
            m=results[f'{fmt}-{clock}'];m['speedup_vs_old']=oldm['device_seconds']/m['device_seconds']
            m['frequency_speedup_vs_optimized_50']=results[f'{fmt}-50']['device_seconds']/m['device_seconds']
            m['phases_speedup_vs_old']={k:oldm['phases'][k]['device_ms']/m['phases'][k]['device_ms'] for k in ('prefill','decode')}
            for key in ('DDR_read_bytes','DDR_write_bytes','generated_token_ids'):need(m[key]==oldm[key],'Work/traffic changed: '+key)
            need(m['counters']['INSTR']==oldm['counters']['INSTR'],'Dynamic instruction work changed')
    for clock in (50,target):compare('compare-quantization-'+str(clock),allreports[f'int8-{clock}'][0],allreports[f'fp4-{clock}'][0],['quantization'])
    adapter=helper('final_adapter',ROOT/'rtl/vivado2018_adapter.py')
    upstream=json.loads((Path(stage['implementation']).parent/'upstream-before.json').read_text())
    need(adapter.manifest()==upstream,'Upstream changed')
    routed=json.loads(Path(stage['implementation']).read_text());old_resources=adapter.resources(Path('D:/workspace/moe_lab/output/zcu102-d128-system/20261126T132712047334Z/utilization.txt'))
    resource_change={k:{'old':old_resources[k]['used'],'optimized':routed['resources'][k]['used'],
        'delta':routed['resources'][k]['used']-old_resources[k]['used']} for k in ('lut','ff','bram_tiles','dsp')}
    acceptance={'passed':True,'evidence':'board','scope':'Step8.3d-2 only','results':results,'comparisons':comparisons,
        'upstream_unchanged':True,'source_sha256':{n:sha(ROOT/n) for n in SOURCE_FILES},
        'implementation_report':{'path':stage['implementation'],'sha256':sha(Path(stage['implementation']))},
        'hardware_audit':json.loads((staging/'generated-hardware-audit.json').read_text()),
        'implementation_resources':{'evidence':'implementation-not-board-power','change':resource_change,'timing':routed['timing']},
        'raw_report_sha256':{k:sha(v[0]) for k,v in allreports.items()},
        'verification':{'single_routed_bitstream':True,'clock_profiles_requested_mhz':[50,target],'quantizations':['int8','fp4'],
            'raw_logits_positions_independently_verified':sum(len(v[1]['positions']) for v in allreports.values()),
            'raw_logits_bytes_independently_verified':sum(p['logits_bytes'] for v in allreports.values() for p in v[1]['positions']),
            'micro_full_images_independently_verified':micro_verified},
        'limits':['One short request/profile; latency percentiles are descriptive only.',
            'Same-frequency memory experiment combines dual HP and four reads; cannot isolate their individual gains.',
            'DDR read window rate is application effective throughput, not measured DDR controller saturation.',
            'No Step8.4, long-context, sustained thermal or concurrent-client validation.']}
    save(out/'report.json',acceptance)
    lines=['# Step8.3d-2 实板优化对照','',
        '固定输入 The capital of France is，生成 4 个 token；每组 5 次 prefill RUN + 3 次 decode RUN。',
        '先同为 50 MHz 比较访存通路，再用同一新位流比较时钟；双 HP 共享 PS DDR，不是两套 DDR。','',
        '|格式/版本|实际 MHz|8次设备总秒数|窗口读 MB/s|相对旧版加速|','|---|---:|---:|---:|---:|']
    for fmt in ('int8','fp4'):
        for version in ('old',50,target):
            m=results[f'{fmt}-{version}'];lines.append(f"|{fmt}/{version}|{m['clock_hz']/1e6:.6f}|{m['device_seconds']:.6f}|{m['DDR_read_window_MBps']:.2f}|{m.get('speedup_vs_old',1):.3f}×|")
    lines+=['','|资源（布局布线统计）|旧版|优化版|变化|','|---|---:|---:|---:|']
    for k,v in resource_change.items():lines.append(f"|{k}|{v['old']:g}|{v['optimized']:g}|{v['delta']:+g}|")
    lines+=['','每组原始 logits 逐位核对；DDR 读写字节与动态指令数保持一致。模型写入与完整回读时间单独记录，不计入设备 RUN 加速。',
        '新位流 CORE_KHZ 标记布线目标；50MHz 与高频实板耗时均按驱动 clk_get_rate 读出的实际运行时钟换算。',
        '13 项计数器各有独立含义且可能重叠，不能直接相加成模块延迟占比。',
        'MXU_BUSY 包括等待权重，接近 100% 不表示算术单元满载；MXU_MAC 才是消耗权重块的步数。',
        'MXU_IMPL=2 的行尚未填满时也可能等待访存，但这类 blocked 等待未计入 MXU_STARVE；DRAM_WAIT 只统计部分请求侧反压。因此不能把剩余周期全部归为计算，也不能用较低的 DRAM_WAIT 排除访存瓶颈。','',*acceptance['limits']]
    (out/'memory-optimization-review.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps({'passed':True,'report':str(out/'report.json')}),flush=True);return 0


def main():
    ap=argparse.ArgumentParser(description=__doc__);g=ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--prepare',action='store_true');g.add_argument('--build',type=Path)
    g.add_argument('--stage-board',type=Path);g.add_argument('--seal',type=Path);g.add_argument('--run-batch',type=Path)
    g.add_argument('--collect',type=Path)
    ap.add_argument('--mhz',type=int,choices=(75,100),default=100);a=ap.parse_args()
    if a.prepare:return prepare(a.mhz)
    if a.build:return build(a.build.resolve())
    if a.stage_board:return stage_board(a.stage_board.resolve())
    if a.seal:return seal(a.seal.resolve())
    if a.collect:return collect(a.collect.resolve())
    return run_batch(a.run_batch.resolve())


if __name__=='__main__':raise SystemExit(main())
