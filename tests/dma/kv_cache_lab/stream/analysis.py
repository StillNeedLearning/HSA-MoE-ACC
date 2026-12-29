"""Rebuild paired statistics, transfer break-even and held-out layout examples."""
from common import *
from statistics import median
import argparse
from collections import defaultdict

def load_int(path):
    with path.open(encoding='ascii',newline='') as f:
        return [{k:(int(v) if v.lstrip('-').isdigit() else v) for k,v in r.items()}
                for r in csv.DictReader(f)]

def triple(data):
    groups=defaultdict(dict)
    for row in data:
        if row['q']==4:
            key=row['name']
            need(row['v'] not in groups[key],'duplicate plan '+key)
            groups[key][row['v']]=row
    for name,group in groups.items():
        if len(group)<3:continue
        f,b,w=group[4],group[2],group[6]
        for k in ('mode','prob','seed','n','first','q'):
            need(f[k]==b[k]==w[k],name+': unmatched condition '+k)
        yield name,f,b,w

def pct(base,test):
    return (base-test)*100/base

def threshold(charge,gain,n):
    # Strictly better than holding the original layout, after paying for copy.
    return charge*n//gain+1 if gain>0 else 'none'

def paired(root):
    moves=load_int(root/'layout/migrations.csv')
    move_index={(r['mode'],r['prob'],r['seed']):r for r in moves}
    for suite in ('calibration','paired','corners','qst'):
        data=load_int(root/suite/'sessions.csv')
        for name,f,b,w in triple(data):
            n=f['n']; m,p,s=f['mode'],f['prob'],f['seed']
            move=move_index[(m,p,s)]
            cost=move['to_B']
            # Only the full 17-token comparison set is used for extrapolations.
            ref=f['cycles']; grouped=b['cycles']; combined=w['cycles']
            yield dict(suite=suite,name=name,mode=m,prob=p,seed=s,n=n,
                fifo=ref,b=grouped,wc=combined,aw_fifo=f['writes'],aw_b=b['writes'],aw_wc=w['writes'],
                wc_saved_pct=f"{pct(ref,combined):.5f}",b_saved_pct=f"{pct(ref,grouped):.5f}",
                wc_vs_b_pct=f"{pct(grouped,combined):.5f}",slow_fifo=f['slowest'],slow_b=b['slowest'],
                slow_wc=w['slowest'],wc_slow_delta=w['slowest']-f['slowest'],drain_wc=w['drain'],
                move=cost,round_trip=move['round_trip'],
                fifo_to_b_break_even=threshold(cost,ref-grouped,n) if n==17 else 'na',
                wc_to_b_break_even=threshold(cost,combined-grouped,n) if n==17 else 'na',
                b_to_wc_break_even=threshold(move['to_original'],grouped-combined,n) if n==17 else 'na')

def groups(rows):
    d=defaultdict(list)
    for r in rows:
        if r['n']==17 and r['suite'] in ('qst','paired','calibration'):
            d[(r['suite'],r['prob'],r['mode'])].append(r)
    for (suite,p,m),g in sorted(d.items()):
        win=[float(r['wc_saved_pct']) for r in g]
        ahead=[float(r['wc_vs_b_pct']) for r in g]
        deltas=[r['wc_slow_delta'] for r in g]
        yield dict(suite=suite,prob=p,mode=m,delay=24 if m==5 else 8,cases=len(g),
              wc_win_fifo=sum(x>0 for x in win),wc_win_b=sum(x>0 for x in ahead),
              wc_vs_fifo_median=f'{median(win):.4f}',wc_min=f'{min(win):.4f}',wc_max=f'{max(win):.4f}',
              wc_vs_b_median=f'{median(ahead):.4f}',b_vs_fifo_median=f"{median(float(r['b_saved_pct']) for r in g):.4f}",
              wc_slower_worst=sum(x>0 for x in deltas),wc_slow_delta_median=median(deltas),
              move_median=median(r['move'] for r in g))

def holdout(rows):
    # Historical costs are fitted on seeds 23 and 24 only, no look-ahead
    # at the evaluation seed. The regimes are assumed known to the selector.
    # 85 and 340 are 5 and 20 identical independently fenced 17-token jobs.
    paired=[r for r in rows if r['suite']=='paired']
    need(len(paired)==30,'missing pair')
    for p in (10,20,35):
        for m in (4,5):
            stats=[r for r in paired if r['prob']==p and r['mode']==m]
            train=[r for r in stats if r['seed']<20261225]
            test=[r for r in stats if r['seed']>=20261225]
            need(len(train)==2 and len(test)==3,'train/test split')
            for steady in ('fifo','wc'):
                lower=min(r[steady]-r['b'] for r in train)
                charge=max(r['move'] for r in train)
                for jobs in (1,5,20):
                    switch=jobs*lower>charge
                    for r in test:
                        kept=jobs*r[steady]
                        changed=jobs*r['b']+r['move']
                        picked=changed if switch else kept
                        yield dict(prob=p,mode=m,initial=steady,tokens=jobs*17,seed=r['seed'],
                          train_gain_17=lower,train_cost=charge,choose='b' if switch else steady,
                          keep=kept,move_to_b=changed,selected=picked,saved=kept-picked,
                          regret=picked-min(kept,changed))

def derive(root,verify):
    rows=list(paired(root))
    stats=list(groups(rows))
    examples=list(holdout(rows))
    report(root/'comparison.csv',rows,verify)
    report(root/'sensitivity.csv',stats,verify)
    report(root/'layout_policy.csv',examples,verify)
    print(csv_text(stats))
    for steady in ('fifo','wc'):
        for n in (17,85,340):
            subset=[r for r in examples if r['initial']==steady and r['tokens']==n]
            print(steady,n,'jobs',len(subset),'switches',sum(r['choose']=='b' for r in subset),
                  'losses',sum(r['saved']<0 for r in subset),'net saved',sum(r['saved'] for r in subset),
                  'missed',sum(r['regret'] for r in subset))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--write',action='store_true')
    p.add_argument('--folder',type=Path,default=SAVED)
    args=p.parse_args()
    derive(args.folder,not args.write)
