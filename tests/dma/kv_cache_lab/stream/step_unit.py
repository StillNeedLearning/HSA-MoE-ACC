"""Exercise the per-head first-handshake tagger and both owner directions."""
from common import *
import argparse

def vectors():
    # rule, previous owner, slot, duration, lag, AW/W skew, bad event,
    # capture and apply permissions plus remaining-work bits, repetitions
    for fifo in (0,1):
        for t in range(256):
            yield 'lanes',(1,fifo,t,11800 if not fifo else 12700,9 if not fifo else 25,t%9-4,0,15,1)
        for rule in range(4):
            for lag in (9,13,17,21,25):
                for size in ((11562,11563,12232,12233)if not fifo else(11399,11400,13100,13101)):
                    yield 'band',(rule,fifo,3,size,lag,1-fifo*2,0,15,2)
            for perm in range(16):
                yield 'veto',(rule,fifo,0,11900,9 if not fifo else 25,0,0,perm,1)
        for err in range(1,13):
            yield 'fault',(1,fifo,255,12000,9 if not fifo else 25,-2,err,15,1)

def check(out,verify=True):
    log=read(out/'run.log')
    log_pass(log,'per-QST capture')
    for p,phrase in [('compile.log','analyzing module step_choice'),('elab.log','Built simulation snapshot')]:
        raw=read(out/p)
        need('ERROR:' not in raw and phrase in raw,'tap build')
    records=items(log,'TAP_CASE');table=[]
    seen=set()
    for j,(kind,v)in enumerate(vectors()):
        rule,fifo,t,size,lag,skew,err,perm,n=v
        active=int(bool(perm&4))
        eligible=(11400<=size<=13100 if fifo else 185004<=size*16<195718)
        malformed=int(err not in (0,2))
        for rep in range(n):
            obs=records[len(table)]
            on=not (rep and not rule)
            want=0
            if on and active and eligible and perm&1 and not err:
                if lag==9 and (rep or rule in (0,1)):want=1
                if lag==25 and (rep or rule!=3):want=2
            change=int((fifo,want)in ((0,1),(1,2)) and perm&10==10)
            need([obs[k]for k in ('id','rep','active','action','change','malformed','seen')]==
                  [j,rep,active*on,want,change,malformed,size],'tap decision '+str((v,obs)))
            if not malformed:
                need(obs['count']==obs['a']==obs['w']==obs['b']==4*on and
                     obs['low']==(lag if on else 255) and obs['high']==((lag+int(err==2)) if on else 0),
                     'wrong first handshake or mixed latency '+str((v,obs)))
            if change:seen.add((fifo,rule))
            table.append(dict(kind=kind,rule=rule,fifo=fifo,slot=t,duration=size,lag=lag,
                           skew=skew,err=err,permission=perm,**obs))
    need(len(table)==len(records)==984 and len(seen)==8,'selection coverage')
    report(out/'cases.csv',table,verify)
    print('PASS:',len(table),'owner and split-channel checks')

def run(d):
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='step_check_') as td:
        w=Path(td)
        try:
            compile_sim(w,[HERE/'step_choice.sv',HERE/'tb_step_choice.sv'],'tb_step_choice')
            data=list(vectors())
            (w/'vectors.txt').write_text(''.join(' '.join(map(str,v))+'\n'for _,v in data),encoding='ascii',newline='\n')
            simulate(w,dict(count=len(data)))
        finally:
            for f in ('compile.log','elab.log','run.log'):
                if (w/f).is_file():shutil.copyfile(w/f,d/f)
    check(d,False);check(d)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',default='check',choices=('run','check'))
    if p.parse_args().action=='run':
        tools();run(dest('step_unit'))
    else:check(SAVED/'step_unit')
