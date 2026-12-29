"""Compare matched XSim runs. Positive savings mean fewer cycles than variant 3."""
from collections import defaultdict
from pathlib import Path
from statistics import median
import csv
import struct
import sys
from run import ROOT, verify_results, check_vectors, need, SEEDS, RATES
from reference import POSITIONS

def summarize(path):
    check_vectors(ROOT)
    rows=verify_results(path,['baseline','vectors','sensitivity'])
    pairs=defaultdict(dict)
    for r in rows:
        pairs[(r['suite'],r['sample'],r['mode'],r['credit'],r['prob'],r['seed'])][r['variant']]=r['total']
    stats=[]
    for (suite,sample,mode,credit,prob,seed),v in sorted(pairs.items()):
        need(len(v)==6,'Missing variant')
        saving=(v[3]-v[2])*100/v[3]
        stats.append([suite,sample,mode,credit,prob,seed,v[3],v[1],v[0],v[2],v[4],v[5],v[3]-v[2],v[4]-v[2],v[5]-v[2],round(saving,6),round((v[4]-v[2])*100/v[4],6),round((v[5]-v[2])*100/v[5],6)])
        if suite=='baseline' and credit==8:
            print(f'mode {mode} original {v[3]}, split {v[1]}, A {v[0]}, B {v[2]}, FIFO {v[4]}, FIFO+prefetch {v[5]}, savings {saving:.2f}%')
    print('pause_pct, delay_cycles, then B vs original, FIFO, FIFO+prefetch (median/min/max/wins), median cycles O,B,F,F+')
    need(len(stats)==66, 'Bad set of paired results')
    for p in RATES:
        for m in (4,5):
            z=[s for s in stats if s[0]=='sensitivity' and s[4]==p and s[2]==m]
            assert len(z)==len(SEEDS)
            parts=[]
            for j in (-3,-2,-1):
                d=[s[j] for s in z]
                parts.append('%.2f/%.2f/%.2f/%d'%(median(d),min(d),max(d),sum(x>0 for x in d)))
            print(p,8 if m==4 else 24,*parts,*[median(s[j] for s in z) for j in (6,9,10,11)])
    words=(ROOT/'data'/'gold.hex').read_text().splitlines()
    values=[struct.unpack('>f',bytes.fromhex(x))[0] for x in words]
    print('position, exact fixed, Q-based exact/2048, max abs error, mean abs error')
    for j,pos in enumerate(POSITIONS):
        err=[]
        for lane in range(5):
            for h in range(4):
                offset=((j*5+lane)*4+h)*384+128
                for k in range(offset,offset+128):
                    if lane==0:
                        need(words[k]==words[k+128],'Fixed result changed with splitting')
                    else:
                        err.append(abs(values[k]-values[k+128]))
        print(pos,512,err.count(0),max(err),sum(err)/len(err))
    return stats

if __name__=='__main__':
    folder=Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'results'
    stats=summarize(folder)
    with (folder/'paired.csv').open('w',encoding='ascii',newline='') as f:
        w=csv.writer(f)
        w.writerow('suite sample mode credit prob seed original_256 original_split A128 B16 FIFO FIFO_prefetch B_saved_vs_original B_saved_vs_FIFO B_saved_vs_FIFO_prefetch B_pct_vs_original B_pct_vs_FIFO B_pct_vs_FIFO_prefetch'.split())
        w.writerows(stats)
