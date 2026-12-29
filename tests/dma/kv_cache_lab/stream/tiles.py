"""Verify the transpose alone before using it with the MXU."""
from common import *
import argparse

CONFIGS=(('two',0,0),('two_early',0,1),('rolling',1,1))

def check(out):
    for key,r,e in CONFIGS:
        log=read(out/(key+'.log'))
        log_pass(log,key)
        traces=items(log,'TILE')
        need(len(traces)==3,key+' tests')
        for seq,d in enumerate(traces):
            n=96 if seq==1 else 32
            need([d[k] for k in ('roll','early','seq','tiles','words')]==[r,e,seq,n,n*256] and
                 d['peak']<=(257 if r else 513) and d['simultaneous']>0 and
                 (d['stalls']>0)==bool(seq) and d['cycles']>=d['words'] and
                 (seq!=0 or d['first']==(17 if e else 257)),'tile metrics')
            yield dict(variant=key,**d)

def run(out):
    for key,r,e in CONFIGS:
        with tempfile.TemporaryDirectory(dir=get_cache(),prefix='tile_') as tmp:
            stage=Path(tmp)
            compile_sim(stage,[HERE/'tile_transpose.sv',HERE/'tb_tile.sv'],'tb_tile',dict(ROLL=r,EARLY=e))
            for name in ('compile.log','elab.log'):shutil.copyfile(stage/name,out/(key+'_'+name))
            log=simulate(stage,{})
            shutil.copyfile(stage/'run.log',out/(key+'.log'))
            log_pass(log,key)
            print(key,'PASS',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'tiles')
    a=p.parse_args()
    out=a.folder
    if a.action=='run':
        tools()
        out=dest('tiles')
        run(out)
    rows=list(check(out))
    report(out/'tiles.csv',rows,a.action=='check')
    print(csv_text(rows))
