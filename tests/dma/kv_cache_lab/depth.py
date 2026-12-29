"""Verify the small plain FIFO controls. Updates only private build copies."""
import argparse
import shutil
import tempfile
import time
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from run import ROOT, stage_files, compile_rtl, batch, verify_results, check_vectors, need, tools, get_cache, invoke

SUITES=['baseline','vectors','sensitivity']

def fifo_source(bits):
    # Instance identifier and ports stay identical across isolated test builds.
    need(bits in (6,7),'Choose 64 or 128 entries')
    src=(ROOT/'rtl/fifo4k.sv').read_text(encoding='ascii')
    for old,new in [('4 KiB',str((1<<bits)//64)+' KiB'),('[8:0]',f'[{bits}:0]'),
                    ('[7:0]',f'[{bits-1}:0]'),('0:255',f'0:{(1<<bits)-1}'),
                    ("8'd1",f"{bits}'d1"),("9'd256",f"{bits+1}'d{1<<bits}")]:
        need(old in src,'Review FIFO template before resizing')
        src=src.replace(old,new)
    return src

def build(bits,work):
    work.mkdir()
    stage_files(work)
    (work/'fifo4k.sv').write_text(fifo_source(bits),encoding='ascii')
    compile_rtl(work)

def route(bits,work):
    # Apply the same constraints and implementation flow as the 4 KiB control.
    shutil.copyfile(ROOT/'sim/timing.xdc',work/'timing.xdc')
    area=(ROOT/'sim/area.tcl').read_text().replace('foreach mode {direct grouped fifo4k}','foreach mode {fifo4k}')
    (work/'area.tcl').write_text(area,encoding='ascii')
    invoke(work,'vivado','-mode batch -source area.tcl -notrace',work/'area.out',1800)
    need('ROUTED ' in (work/'vivado.log').read_text(errors='replace'),'Routing failed')

def compare(folder):
    four=[r for r in verify_results(ROOT/'results',SUITES) if r['variant']==4]
    for bits in (6,7):
        dst=folder/('k'+str(1<<(bits-6)))
        small=verify_results(dst,SUITES,(4,))
        need(len(small)==len(four)==66,'Missing FIFO samples')
        need(all(r['peakbuf']<=1<<bits for r in small),'FIFO overflow')
        need((dst/'fifo4k.sv').read_text(encoding='ascii')==fifo_source(bits),'Incorrect FIFO version')
        diff=[a['total']-b['total'] for a,b in zip(small,four)]
        if folder==ROOT/'results/depth':
            need(small==four,'Saved depth measurements changed')
        print(1<<(bits-6),'KiB |',len(small),'rows | equal cycles',diff.count(0),
              '| delta min/max',min(diff),max(diff),'| peak bytes',16*max(r['peakbuf'] for r in small),
              '| all fields equal:',small==four)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--jobs',type=int,choices=range(1,7),default=2)
    args=parser.parse_args()
    check_vectors(ROOT)
    if not args.run:
        compare(ROOT/'results/depth')
        return
    tools()
    dest=ROOT/'runs'/('depth_'+time.strftime('%Y%m%d_%H%M%S')+'_'+str(os.getpid()))
    dest.mkdir(parents=True)
    print('Results',dest,flush=True)
    with tempfile.TemporaryDirectory(prefix='depth_',dir=get_cache()) as temp:
        with ThreadPoolExecutor(max_workers=2) as pool:
            work={bits:Path(temp)/str(bits) for bits in (6,7)}
            builds={bits:pool.submit(build,bits,work[bits]) for bits in work}
            reports=[]
            for bits in work:
                builds[bits].result()
                dst=dest/('k'+str(1<<(bits-6)))
                reports.append((work[bits],dst,pool.submit(route,bits,work[bits])))
                batch(SUITES,work[bits],dst,args.jobs,(4,))
            for src,dst,job in reports:
                job.result()
                shutil.copyfile(src/'fifo4k.sv',dst/'fifo4k.sv')
                for rpt in src.glob('fifo4k_*.rpt'): shutil.copyfile(rpt,dst/rpt.name)
    compare(dest)

if __name__=='__main__':
    main()
