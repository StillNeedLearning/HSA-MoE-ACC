"""Check permission flags, price boundaries and malformed measurement traces."""
from common import *
import argparse,response

def vectors():
    app=response.adv.calibration()[2]
    for ms in (app['begin']-1,app['begin'],190408,app['end_exclusive']-1,app['end_exclusive']):
        for lag in (9,17,25):
            for n in (0,1,35,36,39,40,64,71,72,78,79,65535):
                for back in (0,1):yield 'price',(ms,n,back,255,*([lag]*4),0,16)
    for lag in (9,25):
        for j in range(8):
            for back in (0,1):
                for n in (17,100):
                    yield 'permission',(190408,n,back,255^(1<<j),*([lag]*4),0,16)
    for v in [(9,25,25,9),(9,9,10,9),(24,25,25,25),(8,)*4,(26,)*4,(255,)*4]:
        yield 'unknown',(190408,100,0,255,*v,0,16)
    for j in range(1,11):yield 'malformed',(190408,128,0,255,9,9,9,9,j,16)
    yield 'overflow',(190408,128,0,255,25,256,25,25,0,16)
    for n in (0,1,15):yield 'short',(190408,128,0,255,25,25,25,25,0,n)

def check(d,verify=True):
    log=read(d/'run.log')
    log_pass(log,'watcher')
    found=items(log,'RESPONSE')
    bench=list(vectors())
    need(len(found)==len(bench)==444,'observer trials')
    result=[]
    for j,((kind,v),x) in enumerate(zip(bench,found)):
        duration,n,back,flags,*rest=v
        vals=rest[:4];err,steps=rest[4:]
        bad=kind in ('malformed','overflow')
        valid=int(not bad and steps==16)
        price=action=0
        if valid:
            price,_=response.expected(duration,min(vals),max(vals),n,back)
            if price and flags&248==248 and n:
                if vals[0]==25 or flags&4:
                    if n>=price and flags&3==3:action=3
                    else:action=1 if vals[0]==9 else 2
        need((j,int(bad),valid,price,action)==tuple(x[k]for k in ('id','invalid','valid','price','action')),
             'unexpected advice: '+str((v,x)))
        if not bad:
            need(x['low']==min(vals) and x['high']==max(vals) and x['observed']==sum(duration//16+
                 (s<duration%16) for s in range(steps)) and x['count']==4,'counter mismatch')
        result.append(dict(group=kind,requested=duration,left=n,restore=back,flags=flags,
                           delay0=vals[0],delay1=vals[1],delay2=vals[2],delay3=vals[3],fault=err,steps=steps,**x))
    report(d/'guard.csv',result,verify)
    print('PASS:',len(result),'handshake and permission vectors')

def run(d):
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='tap_unit_') as td:
        p=Path(td)
        try:
            compile_sim(p,[HERE/'response_advisor.sv',HERE/'tb_response.sv'],'tb_response')
            data=list(vectors())
            (p/'vectors.txt').write_text(''.join(' '.join(map(str,v))+'\n'for _,v in data),encoding='ascii',newline='\n')
            simulate(p,dict(count=len(data)))
        finally:
            for name in ('compile.log','elab.log','run.log'):
                if (p/name).is_file():shutil.copyfile(p/name,d/name)
    check(d,False);check(d)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run'),nargs='?',default='check')
    a=p.parse_args()
    if a.action=='run':
        tools()
        run(dest('watch_unit'))
    else:check(SAVED/'watch_unit')
