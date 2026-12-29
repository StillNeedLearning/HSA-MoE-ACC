"""Physical port driver, using the implementation under test as the only source."""
from common import *
import measure,argparse
TRIALS=((0,0,1,0,0),(0xfffe0000,255,8,0,0),(0xf00,6,2,1,0),(0x7fffff00,128,4,0,0),
        (0xffff00,15,8,0,1),(0x33333300,127,4,0,2),(0xfffe0000,255,8,0,3),(0xfffe0000,1,8,1,0))
def parse(d,g,v):
    log=read(d/'run.log')
    log_pass(log,d)
    need(items(log,'BASE')==[dict(rejected_changes=256,low_bytes=255,overflow=1)],'base probes')
    need(items(log,'BANK_XOR')==[dict(group=g,rows=512,width=g*2)],'wrong SRAM permutation')
    rows=items(log,'PORT')
    need(len(rows)==len(TRIALS),'skipped episode')
    for i,(r,(base,slot,cap,serial,cancel)) in enumerate(zip(rows,TRIALS),1):
        need([r[k] for k in ('id','group','route','base','slot','cap','serial','cancel')]==
             [i,g,v,base,slot,cap,serial,cancel],'test parameters')
        need(r['ar']==r['receipts']==512 and r['words']==r['sent']==8192 and
             0<r['peak']<=cap and r['split'] and r['pauses'] and r['late']>=23,'bus counts')
        need(r['commits']==int(not serial and not cancel) and r['fault']==r['dirty']==int(bool(cancel)) and
             r['published']==int(not cancel),'bad release')
    return rows

def simulate_port(out,g,v):
    d=out/f'g{g}_r{v}'
    d.mkdir()
    with tempfile.TemporaryDirectory(dir=get_cache(),prefix='solo_') as t:
        w=Path(t)
        src=w/'src'
        src.mkdir()
        files=[]
        for fn in measure.suites()['striped_compare'][0]:
            if fn=='vcombine.sv':
                flags=''.join(chr(96)+'define '+m+'\n' for m in ('WITH_SCAN_FLUSH','WITH_STACK','BANK_XOR'))
                (src/fn).write_text(flags+read(HERE/fn),encoding='ascii')
                files.append(src/fn)
            elif fn=='fifo4k.sv':files.append(LAB/'results/depth/k1/fifo4k.sv')
            else:files.append(HERE/fn)
        try:
            compile_sim(w,files+[HERE/'tb_port.sv'],'tb_port',dict(GROUP=g,ROUTE=v))
            simulate(w,{})
        finally:
            for f in ('compile.log','elab.log','run.log'):
                if (w/f).exists():shutil.copyfile(w/f,d/f)
    print(g,v,len(parse(d,g,v)),'episodes passed',flush=True)

def check(out,verify=True):
    rows=[]
    for g in (16,8):
        old=parse(out/f'g{g}_r2',g,2)
        new=parse(out/f'g{g}_r3',g,3)
        need([dict(r,route=3) for r in old]==new,'optimisation changed handshakes')
        rows+=old+new
    report(out/'ports.csv',rows,verify)
    print('PASS: 32 directly driven V scans, 12 late cancellations blocked, all returned bytes checked')
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','check'),nargs='?',default='check')
    p.add_argument('--folder',type=Path,default=SAVED/'port')
    a=p.parse_args()
    if a.action=='run':
        tools()
        d=dest('port')
        for g in (16,8):
            for v in (3,2):simulate_port(d,g,v)
        check(d,False)
        check(d)
    else:check(a.folder)
