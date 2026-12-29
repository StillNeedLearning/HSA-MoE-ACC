"""FP32 rounding differences for old split commands vs one 256-position MM.
This is an arithmetic audit of saved inputs, not an RTL run or a model score.
"""
from common import *
import vectors,struct,argparse,math

def count(t):
    different=0;total=0;first=None;largest=None;abs_sum=0.0
    for lane in range(4):
        sample=vectors.reference(t,lane)[1].splitlines()
        for head in range(4):
            off=head*384
            for d in range(128):
                a,b=sample[off+128+d],sample[off+256+d]
                left=struct.unpack('>f',bytes.fromhex(a))[0]
                right=struct.unpack('>f',bytes.fromhex(b))[0]
                need(math.isfinite(left) and math.isfinite(right),'nonfinite reference')
                diff=abs(left-right)
                total+=1
                if a!=b:
                    different+=1
                    abs_sum+=diff
                    if first is None:first=(head*4+lane,d,a,b)
                    if largest is None or diff>largest[0]:largest=(diff,head*4+lane,d,a,b)
    if first is None:first=('','','','')
    if largest is None:largest=(0.0,'','','','')
    return dict(t=t,total=total,different=different,max_abs=largest[0],sum_abs=abs_sum,
        first_q=first[0],first_dim=first[1],first_split=first[2],first_full=first[3],
        max_q=largest[1],max_dim=largest[2],max_split=largest[3],max_full=largest[4])

def groups(rows):
    for lo,hi in ((0,127),(128,255),(256,272),(256,512),(0,512)):
        tests=rows[lo:hi+1]
        total=sum(r['total'] for r in tests)
        diff=sum(r['different'] for r in tests)
        maximum=max(tests,key=lambda x:x['max_abs'])
        yield dict(lo=lo,hi=hi,total=total,different=diff,percent=f"{100*diff/total:.6f}",
                   max_abs=maximum['max_abs'],mean_abs=math.fsum(r['sum_abs'] for r in tests)/total,
                   at_t=maximum['t'] if diff else '',at_q=maximum['max_q'],at_dim=maximum['max_dim'],
                   split=maximum['max_split'],full=maximum['max_full'])

def check(out,verify,full=True):
    if full:
        rows=[count(t) for t in range(513)]
    else:
        # Quick check reads all totals and recomputes the critical boundary inputs.
        with (out/'rounding.csv').open(encoding='ascii',newline='') as f:rows=list(csv.DictReader(f))
        for r in rows:
            for k in ('t','total','different'):r[k]=int(r[k])
            for k in ('max_abs','sum_abs'):r[k]=float(r[k])
        for t in (0,127,128,255,256,257,271,272,511,512):
            need(csv_text([count(t)])==csv_text([rows[t]]),'rounding input '+str(t))
    need([r['t'] for r in rows]==list(range(513)) and all(r['total']==2048 for r in rows),'missing rows')
    sums=list(groups(rows))
    need(sums[0]['different']==0,'nonzero early differences')
    report(out/'rounding.csv',rows,verify)
    report(out/'groups.csv',sums,verify)
    print(csv_text(sums))
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','run','quick'),default='check',nargs='?')
    p.add_argument('--folder',type=Path,default=SAVED/'rounding')
    a=p.parse_args()
    check(dest('rounding') if a.action=='run' else a.folder,a.action!='run',a.action!='quick')
