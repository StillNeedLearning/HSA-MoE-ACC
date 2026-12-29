"""Shared execution helpers. All build products stay under a private ASCII path."""
from pathlib import Path
import sys, os, tempfile, time, shutil, re, csv
LAB=Path(__file__).resolve().parents[1]
HERE=LAB/'stream'
sys.path.insert(0,str(LAB))
from run import tools, get_cache, invoke, need, digest, check_vectors
from depth import fifo_source

SAVED=LAB/'results/stream'
WINDOW_FLAGS=chr(96)+'define WINDOW_POLICY\n'+chr(96)+'define SHARING_HINT\n'
def dest(prefix):
    out=LAB/'runs'/('stream_'+prefix+'_'+time.strftime('%Y%m%d_%H%M%S')+'_'+str(os.getpid()))
    out.mkdir(parents=True)
    print('Results:',out,flush=True)
    return out

def read(p):
    return p.read_text(encoding='utf-8',errors='replace')

def attach_endpoint(files,mode,linked=False,pressure=False):
    # Only edit the temporary testbench. Reuse the reference modules
    # already included by whole.build() and mix.build().
    top=files[-1]
    need(top.name=='tb_stream.sv' and top.parent.name=='source' and
         read(top).count('endmodule')==1 and mode in (2,4,6),'bad endpoint build')
    extras=['v_endpoint.sv']
    if mode!=2:extras+=['tiled_reader.sv','tile_transpose.sv']
    for f in extras:files.insert(-1,HERE/f)
    code=chr(96)+'define V_END_MODE '+str(mode)+'\n'+read(top)
    binding=read(HERE/'endpoint_bind.svh')
    if linked:
        need(mode in (2,4,6),'unsupported direct QST path')
        # Declare endpoint nets before any testbench driver can reference them.
        sep=binding.index('wire e_bad_start')
        code=chr(96)+'define DIRECT_ENDPOINT\n'+code.replace(
            'import otpu_pkg::*;', 'import otpu_pkg::*;\n'+binding[:sep])
        binding=binding[sep:]+'\n'+(read(HERE/'link_trace.svh') if mode==6 and pressure not in ('runtime','early','recheck','bound','quiet','strict','heads','head_port','pages') else
                    'initial $display("DIRECT_LINK qst=1 bus=1 mxu=1");\n')
    if pressure in ('runtime','early','recheck','bound','quiet','strict'):
        need(linked and mode==6,'same layout selection requires a linked WC endpoint')
        code=chr(96)+'define RUNTIME_FIFO\n'+code
        if pressure=='early':code=chr(96)+'define EARLY_FIFO\n'+code
        if pressure in ('recheck','bound','quiet','strict'):
            flag=chr(96)+'define STEP_RECHECK\n'
            code=flag+code
            if pressure in ('bound','quiet','strict'):code=chr(96)+'define TEST_BOUND\n'+code
            if pressure in ('quiet','strict'):code=chr(96)+'define SHORT_IDLE_PATH\n'+code
            if pressure=='strict':code=chr(96)+'define FIXED_FENCE\n'+code
            files.insert(-1,HERE/'step_choice.sv')
            top_pair=top.parent/'runtime_pair.sv'
            top_pair.write_text(flag+read(HERE/'runtime_pair.sv'),encoding='ascii')
            files.insert(-1,top_pair)
            shutil.copyfile(HERE/'step_bind.svh',top.parent.parent/'runtime_bind.svh')
        else:
            files.insert(-1,HERE/'response_advisor.sv')
            files.insert(-1,HERE/'runtime_pair.sv')
            shutil.copyfile(HERE/'runtime_bind.svh',top.parent.parent/'runtime_bind.svh')
    elif pressure:
        need(linked,'pressure monitor requires a directly driven endpoint')
        need(pressure is True or pressure in ('payload','response','heads','head_port','pages'),'unknown monitor')
        binding+='\n'+read(HERE/('payload.svh' if pressure in ('payload','heads','head_port','pages') else 'pressure.svh'))
        if pressure in ('heads','head_port','pages'):
            need(mode in (4,6),'per-head host packing expects original V')
            code=chr(96)+'define PER_HEAD_LAYOUT\n'+code
            if pressure in ('head_port','pages'):code=chr(96)+'define HEAD_ADDR_REG\n'+code
            if pressure=='pages':
                code=chr(96)+'define READ_PAGES\n'+code
                files.insert(-1,HERE/'read_pages.sv')
                shutil.copyfile(HERE/'page_memory.svh',top.parent.parent/'page_memory.svh')
            files.insert(-1,HERE/'head_window.sv')
            binding+='\n'+read(HERE/'head_monitor.svh')
        if pressure=='response':
            need(mode==6,'scale monitor requires the WC endpoint')
            files.insert(-1,HERE/'response_advisor.sv')
            binding+='\n'+read(HERE/'response_bind.svh')
    top.write_text(code.replace('endmodule',binding+'\nendmodule'),encoding='ascii')

def compile_sim(stage,files,top,params=None,debug=False):
    for file in files:
        shutil.copyfile(file,stage/file.name)
    args='-sv '+' '.join(f.name for f in files)
    invoke(stage,'xvlog',args,stage/'compile.log',300)
    params=params or {}
    args=top+' -timescale 1ns/1ps -s stream -mt 3'
    if debug: args+=' -debug typical'
    for key,value in params.items(): args+=' -generic_top "'+key+'='+str(value)+'"'
    invoke(stage,'xelab',args,stage/'elab.log',600)
    need((stage/'xsim.dir/stream/xsimk.exe').is_file(),'snapshot missing')

def simulate(work,opts,seconds=3600,batch=None):
    cmd='-tclbatch '+batch if batch else '-runall'
    args='stream '+cmd+' -log run.log '+' '.join(f'-testplusarg "{k}={v}"' for k,v in opts.items())
    invoke(work,'xsim',args,work/'output.txt',seconds)
    return read(work/'run.log')

def log_pass(log,case):
    need('ALL PASS' in log and not re.search(r'(?im)^\s*(?:Fatal:|ERROR:|FATAL_ERROR:)',log),
         str(case)+' failed\n'+log[-1500:])

def items(log,tag):
    return [{k:int(v) for k,v in re.findall(r'(\w+)=(-?\d+)',s)}
            for s in log.splitlines() if s.startswith(tag+' ')]

def csv_text(rows):
    import io
    f=io.StringIO(newline='')
    w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
    w.writeheader()
    w.writerows(rows)
    return f.getvalue()

def report(file,rows,verify=False):
    s=csv_text(rows)
    if verify: need(read(file)==s,'data differs from raw logs: '+str(file))
    else: file.write_text(s,encoding='ascii',newline='\n')
