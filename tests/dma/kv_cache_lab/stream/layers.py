"""XSim: one combiner with five separately tagged layer slots and a global fence."""
from common import *
import argparse

def check(out,g):
    log=read(out/f'g{g}.log')
    log_pass(log,g)
    d,=items(log,'LAYERS')
    need(d['group']==g and d['banks']==4 and d['tokens']==33 and d['layers']==5 and
         d['fills']==165 and d['switches']==169 and d['drains']==5*(273//g-241//g+1)+1 and
         d['reads']==170*8192 and d['stale']>0 and d['all_idle']==1,'layer coverage')
    return d

def run(out,g,interleaved=False,segmented=False,paired=False):
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='layer_') as temp:
        stage=Path(temp)
        src=stage/'src'
        src.mkdir()
        files=[]
        for f in ('vcombine.sv','tb_wc.sv'):
            flags=chr(96)+'define MULTI_CONTEXT\n'
            if interleaved:flags+=chr(96)+'define BANK_XOR\n'
            if segmented:flags+=chr(96)+'define SEGMENT_FIVE\n'
            if paired:flags+=chr(96)+'define PAIR_TAIL\n'
            (src/f).write_text(flags+read(HERE/f),encoding='ascii')
            files.append(src/f)
        shutil.copyfile(HERE/'tb_layers.svh',stage/'tb_layers.svh')
        shutil.copyfile(LAB/'data/incoming.hex',stage/'incoming.hex')
        compile_sim(stage,files,'tb_wc',dict(GROUP=g,BANKS=4))
        for f in ('compile.log','elab.log'): shutil.copyfile(stage/f,out/(f'g{g}_'+f))
        simulate(stage,{})
        shutil.copyfile(stage/'run.log',out/f'g{g}.log')
    print(check(out,g),flush=True)

def check_split(out,verify,paired=False):
    rows=[]
    for g in (4,8,16):
        d=check(out,g)
        log=read(out/f'g{g}.log')
        need(items(log,'TAIL_PAIR')==([dict(ports=2,rows=1024,pairs=2)] if paired else []),
             'fifth layer geometry')
        need(d==check(SAVED/'striped',g) and items(log,'BANK_SPLIT')==[dict(common=2048,tail=512)] and
             items(log,'BANK_XOR')==[dict(group=g,rows=2560,width=2*g)],'five-layer map mismatch')
        pattern=r'\$finish called at time\s*:\s*([0-9]+\s+\w+)'
        need(re.search(pattern,log)[1]==re.search(pattern,read(SAVED/'striped'/f'g{g}.log'))[1],
             'five-layer elapsed time')
        rows.append(d)
    report(out/'layers.csv',rows,verify)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run'),nargs='?',default='check')
    p.add_argument('--folder',type=Path)
    p.add_argument('--split',action='store_true',help='test independent storage for the last of five layer slots')
    p.add_argument('--paired',action='store_true',help='also share each last-layer RAM between two disjoint ports')
    a=p.parse_args()
    if a.paired:a.split=True
    name='paired_layers' if a.paired else 'split_layers' if a.split else 'layers'
    out=a.folder or SAVED/name
    if a.action=='run':
        tools()
        out=dest(name)
        for g in (4,8,16): run(out,g,a.split,a.split,a.paired)
    if a.split:
        if a.action=='run':check_split(out,False,a.paired)
        check_split(out,True,a.paired)
    else:report(out/'layers.csv',[check(out,g) for g in (4,8,16)],a.action=='check')
    print('PASS: three configurations, five interleaved contexts.')
if __name__=='__main__': main()
