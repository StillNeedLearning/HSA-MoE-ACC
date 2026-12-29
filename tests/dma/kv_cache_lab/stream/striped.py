"""Test the compact four-bank layout at equal input rate, with no DDR remap."""
from common import *
from concurrent.futures import ThreadPoolExecutor
import argparse,unit,layers

GROUPS=(4,8,16)

def mapping(g):
    # Check every physical byte, not only values reached by the test vector.
    sites=set()
    for d in range(512):
        banks=set()
        for p in range(g):
            b=(d%4)^(p*4//g)
            byte=p%(g//4)
            location=(b,d,byte)
            need(location not in sites,'aliased byte')
            sites.add(location)
            banks.add(b)
            need(((b^(d%4))*(g//4)+byte)==p,'inverse permutation')
        need(len(banks)==4,'missing read bank')
    for p in range(g):
        for d0 in range(0,512,4):
            need({(d%4)^(p*4//g) for d in range(d0,d0+4)}==set(range(4)),'write conflict')
    return dict(group=g,bank_count=4,width=2*g,rows=512,bytes=len(sites),
                four_lane_writes=128*g,read_rows=512)

def check(out,verify=True):
    single=[]
    multi=[]
    for g in GROUPS:
        ss=out/f'g{g}b4'
        old=SAVED/'unit'/ss.name
        for name in ('no_forward','sweep','layers'):
            is_multi=name=='layers'
            log=read(out/f'g{g}.log' if is_multi else ss/(name+'.log'))
            need(items(log,'BANK_XOR')==[dict(group=g,rows=2560 if is_multi else 512,width=g*2)],
                 'wrong bank map '+name)
            if name=='no_forward':
                need(len(re.findall(r'(?mi)^Fatal:',log))==1 and 'EXPECTED_NO_FORWARD_FAIL word=0' in log,
                     'no-forward control')
            else:
                src=read(SAVED/'layers'/f'g{g}.log' if is_multi else old/'sweep.log')
                for tag in (('LAYERS',) if is_multi else ('SWEEP','EXTRA')):
                    need(items(log,tag)==items(src,tag),'changed observations: '+tag)
                finish=r'\$finish called at time\s*:\s*([0-9]+\s+\w+)'
                a,b=[re.findall(finish,s) for s in (log,src)]
                need(a==b and len(a)==1,'cycle mismatch')
        single.append(unit.check(out,g,4,513))
        multi.append(layers.check(out,g))
    report(out/'mapping.csv',[mapping(g) for g in GROUPS],verify)
    report(out/'sweep.csv',single,verify)
    report(out/'layers.csv',multi,verify)
    print('PASS: every address, three single-layer sweeps and five interleaved slots, same observations and times')

def run(out,jobs):
    with ThreadPoolExecutor(jobs) as pool:
        work=[]
        for g in reversed(GROUPS):
            work+=[pool.submit(unit.run,out,g,4,513,True),pool.submit(layers.run,out,g,True)]
        for t in work:t.result()
    check(out,False)
    check(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check'),nargs='?',default='check')
    p.add_argument('--jobs',type=int,choices=(1,2,3),default=2)
    p.add_argument('--folder',type=Path,default=SAVED/'striped')
    a=p.parse_args()
    if a.action=='check':check(a.folder)
    else:
        tools()
        run(dest('striped'),a.jobs)
