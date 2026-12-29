"""Early release, failure injection, and complete QST/MXU scan-owner replays."""
from common import *
import argparse,mix,session

REPLAY=('end4','slow_end','wrap254','wrap510','rd96p4l0m0')
def trials():
    original={trial[0]:trial for trial in mix.trials(False) if trial[1]=='combined'}
    for k in REPLAY:yield original[k]

def unit_check(out,verify):
    log=read(out/'handoff.log')
    log_pass(log,'handoff')
    data=items(log,'HANDOFF')
    need(len(data)==16,'handoff count')
    for i,d in enumerate(data):
        ok=int(i<=3)
        need((d['id'],d['starts'],d['failed'],d['commits'],d['publish'])==
             (i,int(i not in (10,12,15)),1-ok,ok,ok),'unsafe release '+str(i))
        if ok:need(d['inputs']==d['outputs']==8192 and (i==1 or d['delay']>=12),'premature success')
    need(data[5]['inputs']==8191 and data[9]['inputs']==8193 and
         data[14]['outputs']==8193 and data[3]['delay']>=100,'missing tail/overrun')
    report(out/'handoff.csv',data,verify)
    print('Handoff unit: 4 valid and 12 refused or isolated cases')

def unit_run(out):
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='gate_') as td:
        stage=Path(td)
        compile_sim(stage,[HERE/'scan_owner.sv',HERE/'tb_owner.sv'],'tb_owner')
        for f in ('compile.log','elab.log'):shutil.copyfile(stage/f,out/('unit_'+f))
        simulate(stage,{})
        shutil.copyfile(stage/'run.log',out/'handoff.log')
    unit_check(out,False)
    unit_check(out,True)

def integrated(out,verify,paired):
    steps=[]
    for cond,s,c,o in trials():
        rows=mix.parse_mix(out,cond,s,c,o)
        log=read(out/(c.key+'.log'))
        checks=items(log,'OWNER')
        need(len(checks)==c.n,'missing owner counters')
        if paired:
            ref=mix.parse_mix(SAVED/'mix',cond,s,c,o)
            need(ref==rows,'owner differs from independent scheduling')
        for r,d in zip(rows,checks):
            fence=int(r['ack']==512)
            need(d==dict(t=r['t'],starts=fence,commits=fence,publish=fence),'premature handoff')
            steps.append(dict(**r,commits=fence))
    need(len(steps)==11 and sum(r['commits'] for r in steps)==7,'incomplete replay')
    report(out/'steps.csv',steps,verify)
    print(len(steps),'QST/MXU steps,',sum(r['final'] for r in steps),'TMEM results and 7 hardware commits')

def check(out,verify,paired=True):
    unit_check(out,verify)
    integrated(out,verify,paired)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','unit','check'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'protect')
    a=p.parse_args()
    if a.action=='check':check(a.folder,True)
    else:
        tools()
        out=dest('protect' if a.action=='run' else 'gateunit')
        unit_run(out)
        if a.action=='run':
            with tempfile.TemporaryDirectory(dir=get_cache(),prefix='owner_') as tmp:
                stage=Path(tmp)
                mix.build(stage,out,owner=True)
                for trial in trials():mix.run(stage,out,*trial)
            paired=(SAVED/'mix/steps.csv').is_file()
            integrated(out,False,paired)
            check(out,True,paired)
