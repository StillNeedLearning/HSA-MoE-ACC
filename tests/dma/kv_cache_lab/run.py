"""Run and check the Vivado KV experiments. Python >=3.9, standard library only."""
import argparse
import concurrent.futures as futures
import csv
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from reference import POSITIONS, expected, pauses, save

ROOT = Path(__file__).resolve().parent
RTL_FILES = 'otpu_pkg otpu_fp otpu_fpipe otpu_tech_ram otpu_tech_dsp otpu_axi_rs otpu_tmem otpu_actram otpu_mxu vpath fifo4k bench'.split()
DATA_FILES = ['incoming.hex', 'act.hex', 'gold.hex', 'pause.hex']
SEEDS = range(20261223, 20261228)
RATES = (10,20,35)
FIELDS = ['suite','job','prob','seed','sample','pos','mode','credit','variant','write','read','total','final','acc_reads','tmwrites','compute','peakbuf','peakbus','stall','starve','first']

def need(cond,msg):
    if not cond:
        raise RuntimeError(msg)

def check_vectors(base):
    folder=base/'data'
    need(list(expected(folder))==(folder/'gold.hex').read_text().splitlines(),'golden vector mismatch')
    need(list(pauses())==(folder/'pause.hex').read_text().splitlines(),'random replay mismatch')

def jobs(suite):
    # Each run uses its own private snapshot and data. Batch results are accepted
    # only when the log contains all rows, no fatal messages, and ALL PASS.
    if suite=='demo':
        yield 'demo',8,1,1,0,0,0,0
    elif suite=='baseline':
        for credit in (8,1,2,4):
            for m in (0,2):
                yield f'b_c{credit}_m{m}',credit,m,m+1,0,0,20,20261223
    elif suite=='vectors':
        for s in range(0,20,2):
            yield f'v_s{s:02}',8,1,1,s,s+1,0,0
    elif suite=='sensitivity':
        for seed in SEEDS:
            for p in RATES:
                yield f'r_p{p}_s{seed}',8,4,5,0,0,p,seed
    else:
        raise ValueError(suite)

def parse(suite,job,log,variants=range(6)):
    name,credit,m0,m1,s0,s1,prob,seed=job
    need('ALL PASS' in log and not re.search(r'(?im)^\s*(?:Fatal:|ERROR:|FATAL_ERROR:)',log),f'{name}: simulator did not pass')
    rows=[]
    for line in log.splitlines():
        if not line.startswith('RESULT '): continue
        d={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',line)}
        d.update(suite=suite,job=name,prob=prob if d['mode']>=2 else 0,seed=seed if d['mode']>=2 else 0)
        need(set(d)==set(FIELDS),f'{name}: bad result schema')
        need(d['credit']==credit and d['pos']==POSITIONS[d['sample']//5] and
             d['compute']==1024 and d['total']==d['write']+d['read'] and
             d['peakbus']<=credit and d['peakbuf']<=256 and
             d['final']==512 and d['acc_reads']==(0 if d['variant']>=3 else 512) and
             d['tmwrites']==512+d['acc_reads'],f'{name}: invalid counts')
        rows.append(d)
    got=[(d['sample'],d['mode'],d['variant']) for d in rows]
    need(got==[(s,m,v) for s in range(s0,s1+1) for m in range(m0,m1+1) for v in variants],f'{name}: incomplete or reordered run')
    return rows

def invoke(work,tool,args,log,timeout):
    # Arguments here are either fixed strings or integers selected in jobs().
    cmdfile=work/('launch_'+tool+'.cmd')
    cmdfile.write_text('@"%KV_BIN%\\'+tool+'.bat" '+args+'\n',encoding='ascii')
    with log.open('w',encoding='utf-8') as fp:
        proc=subprocess.run([os.environ.get('COMSPEC','cmd.exe'),'/d','/c',cmdfile.name],
                            cwd=work,stdout=fp,stderr=subprocess.STDOUT,timeout=timeout)
    if proc.returncode:
        raise RuntimeError(str(log)+'\n'+log.read_text(errors='replace')[-2400:])

def run_job(suite,job,stage,dest,variants=range(6)):
    name,credit,m0,m1,s0,s1,prob,seed=job
    work=stage/name
    work.mkdir()
    shutil.copytree(stage/'xsim.dir'/'test9',work/'xsim.dir'/'test9')
    for f in DATA_FILES:
        shutil.copyfile(stage/f,work/f)
    if suite=='sensitivity':
        save(work/'pause.hex',pauses(seed,prob))
    pairs=dict(credit=credit,mode=m0,endmode=m1,sample=s0,endsample=s1,variant=variants[0],endvariant=variants[-1])
    if suite=='demo':
        shutil.copyfile(ROOT/'sim/trace.tcl',work/'trace.tcl')
    option='-tclbatch trace.tcl' if suite=='demo' else '-runall'
    args='test9 '+option+' -log run.log '+ ' '.join(f'-testplusarg "{k}={v}"' for k,v in pairs.items())
    invoke(work,'xsim',args,work/'output.txt',1800)
    log=(work/'run.log').read_text(errors='replace')
    rows=parse(suite,job,log,variants)
    shutil.copyfile(work/'run.log',dest/(name+'.log'))
    if suite=='demo':
        shutil.copyfile(work/'kv_demo.vcd',dest/'kv_demo.vcd')
    print(name, len(rows),'passed',flush=True)
    return rows

def batch(which,stage,dest,workers,variants=range(6)):
    dest.mkdir(exist_ok=False)
    rows=[]
    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results=[pool.submit(run_job,s,j,stage,dest,variants) for s in which for j in jobs(s)]
        for result in results: rows.extend(result.result())
    with (dest/'cycles.csv').open('w',encoding='ascii',newline='') as f:
        out=csv.DictWriter(f,fieldnames=FIELDS)
        out.writeheader()
        out.writerows(rows)
    print(f'PASS: {len(rows)} checked rows at {dest}',flush=True)

def tools():
    need(os.name=='nt','Vivado execution requires Windows. The check action also works offline.')
    choices=[]
    if os.getenv('KV_BIN'): choices.append(Path(os.environ['KV_BIN']))
    if os.getenv('XILINX_VIVADO'): choices.append(Path(os.environ['XILINX_VIVADO'])/'bin')
    choices.extend([Path('D:/Xilinx/Vivado/2024.2/bin'),Path('C:/Xilinx/Vivado/2024.2/bin')])
    if shutil.which('vivado.bat'): choices.append(Path(shutil.which('vivado.bat')).parent)
    for p in choices:
        if all((p/(n+'.bat')).is_file() for n in ('vivado','xvlog','xelab','xsim')):
            os.environ['KV_BIN']=str(p.resolve())
            os.environ.setdefault('PROCESSOR_ARCHITECTURE','AMD64')
            if not os.environ['PROCESSOR_ARCHITECTURE']:
                os.environ['PROCESSOR_ARCHITECTURE']='AMD64'
            return
    raise RuntimeError('Set KV_BIN to the Vivado 2024.2 bin directory.')

def inputs():
    files=[ROOT/('sim' if n=='bench' else 'rtl')/(n+'.sv') for n in RTL_FILES]
    return files+[ROOT/'data'/f for f in DATA_FILES]+[ROOT/'sim'/f for f in ('project.tcl','view.tcl','kv_waves.wcfg')]+[ROOT/'rtl'/'LICENSE']

def digest(source):
    return hashlib.sha256(source.read_bytes()).hexdigest()

def stage_files(work):
    for p in inputs(): shutil.copyfile(p,work/p.name)

def compile_rtl(stage):
    args='-sv '+' '.join(n+'.sv' for n in RTL_FILES)
    invoke(stage,'xvlog',args,stage/'compile.log',300)
    invoke(stage,'xelab','bench -timescale 1ns/1ps -debug typical -s test9 -mt 4',stage/'elab.log',600)
    need((stage/'xsim.dir'/'test9'/'xsimk.exe').is_file(),'Snapshot not generated')

def get_cache():
    cache=Path(os.environ.get('KV_BUILD',str(Path(os.environ['LOCALAPPDATA'])/'OpenTPU_KV_Lab'))).resolve()
    need(str(cache).isascii() and len(str(cache))<95,'Set KV_BUILD to a short writable ASCII directory')
    cache.mkdir(parents=True,exist_ok=True)
    return cache

def ensure_project(cache,force):
    # Keep user edits intact. If a staged source was edited, generate a new project.
    pointer=cache/'last_project.txt'
    if pointer.is_file() and not force:
        name=pointer.read_text(encoding='ascii').strip()
        if re.fullmatch(r'project_[A-Za-z0-9_-]+',name):
            old=cache/name
            if (old/'kv_demo/kv_demo.xpr').is_file() and (old/'kv_demo/kv_demo.sim/sim_1/behav/xsim/bench_behav.wdb').is_file() and all(
                    (old/p.name).is_file() and digest(old/p.name)==digest(p) for p in inputs()):
                return old
    work=Path(tempfile.mkdtemp(prefix='project_',dir=cache))
    print('Building a fresh project in',work,flush=True)
    stage_files(work)
    invoke(work,'vivado','-mode batch -notrace -source project.tcl',work/'project.out',1200)
    log=(work/'vivado.log').read_text(errors='replace')
    need('KV_PROJECT_OK' in log,'Project creation failed')
    rows=parse('demo',next(jobs('demo')),log)
    show_demo(rows)
    os.environ['KV_BATCH_CHECK']='1'
    try:
        invoke(work,'vivado','-mode batch -notrace -source view.tcl -log wavecheck.log',work/'wavecheck.out',300)
        need('KV_WAVE_OK' in (work/'wavecheck.log').read_text(errors='replace'),'Wave check failed')
    finally:
        os.environ.pop('KV_BATCH_CHECK',None)
    pointer.write_text(work.name,encoding='ascii')
    return work

def show_demo(rows):
    print('Layout                 Write    Read+compute    Total    Checked')
    for row in rows:
        name=['A128','Original split','B16 prefetch','Original whole','Whole + FIFO','FIFO + prefetch'][row['variant']]
        print(f"{name:20} {row['write']:7d} {row['read']:15d} {row['total']:8d} {row['final']:10d}")

def verify_results(folder,which,variants=range(6)):
    rows=[]
    for suite in which:
        for job in jobs(suite):
            log=(folder/(job[0]+'.log')).read_text(errors='replace')
            rows.extend(parse(suite,job,log,variants))
    with (folder/'cycles.csv').open(encoding='ascii',newline='') as f:
        records=list(csv.DictReader(f))
    need(records==[{k:str(v) for k,v in row.items()} for row in rows],'CSV differs from XSim logs')
    return rows

def implement(cache):
    # The installed part must be named explicitly for an alternate device.
    work=Path(tempfile.mkdtemp(prefix='area_',dir=cache))
    print('Standalone implementation in',work,flush=True)
    for p in ['rtl/vpath.sv','rtl/fifo4k.sv','sim/area.tcl','sim/timing.xdc']:
        shutil.copyfile(ROOT/p,work/Path(p).name)
    invoke(work,'vivado','-mode batch -notrace -source area.tcl',work/'area.out',3600)
    log=(work/'vivado.log').read_text(errors='replace')
    for name in ['direct','grouped','fifo4k']:
        report=(work/(name+'_route.rpt')).read_text(errors='replace')
        need(re.search(r'ROUTED \S+ '+name,log) and
             re.search(r'nets with routing errors\.*\s*:\s*0\s*:',report),name+' not routed cleanly')
        print('Routed',name)
    return 0

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',nargs='?',default='check',
        choices=['check','project','open','waves','area','demo','baseline','vectors','sensitivity','all'])
    parser.add_argument('--jobs',type=int,choices=range(1,7),default=2)
    parser.add_argument('--fresh',action='store_true',help='Build a separate GUI project even if one is cached.')
    args=parser.parse_args()
    suites=['baseline','vectors','sensitivity']
    check_vectors(ROOT)
    if args.action=='check':
        rows=verify_results(ROOT/'results',suites)
        from wavecheck import verify_trace
        folder=ROOT/'results'/'demo'
        demo=verify_results(folder,['demo'])
        verify_trace(folder)
        project_rows=parse('demo',next(jobs('demo')),(folder/'vivado.log').read_text(errors='replace'))
        need(demo==project_rows,'Project demo differs from the command line run')
        need('KV_WAVE_OK' in (folder/'wavecheck.log').read_text(errors='replace'),'No waveform check')
        need([r['total'] for r in demo]==[r['total'] for r in rows if r['suite']=='baseline' and r['mode']==1 and r['credit']==8], 'Default demo differs from the regression')
        print('PASS: vectors, XSim logs, Vivado project, VCD timings and',len(rows),'summary rows.')
        show_demo([r for r in rows if r['suite']=='baseline' and r['mode']==1 and r['credit']==8])
        return
    tools()
    cache=get_cache()
    if args.action=='area': return implement(cache)
    if args.action in ('project','open','waves'):
        work=ensure_project(cache,args.fresh)
        print('Project:',work/'kv_demo/kv_demo.xpr')
        print('Waveform:',work/'kv_demo/kv_demo.sim/sim_1/behav/xsim/bench_behav.wdb')
        if args.action in ('open','waves'):
            cmd='-mode gui -source view.tcl' if args.action=='waves' else '-mode gui kv_demo/kv_demo.xpr'
            (work/'gui.cmd').write_text('@"%KV_BIN%\\vivado.bat" '+cmd+'\n',encoding='ascii')
            return subprocess.call([os.environ['COMSPEC'],'/d','/c','gui.cmd'],cwd=work)
        return
    out=ROOT/'runs'/(time.strftime('%Y%m%d_%H%M%S')+'_'+str(os.getpid()))
    out.parent.mkdir(exist_ok=True)
    which=suites if args.action=='all' else [args.action]
    with tempfile.TemporaryDirectory(prefix='sim_',dir=cache) as w:
        stage=Path(w)
        stage_files(stage)
        print('Compiling simulation...', flush=True)
        compile_rtl(stage)
        batch(which,stage,out,args.jobs)
        for log in ('compile.log','elab.log'): shutil.copyfile(stage/log,out/log)
    rows=verify_results(out,which)
    if args.action=='demo':
        from wavecheck import verify_trace
        verify_trace(out)
        show_demo(rows)
    return 0

if __name__=='__main__':
    sys.exit(main())
