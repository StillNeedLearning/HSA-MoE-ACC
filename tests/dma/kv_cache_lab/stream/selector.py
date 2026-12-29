"""Offline layout selector using only the previous completed job's counters.

Measured jobs last 17 tokens and end at a fence. Concatenations here are cost
projections, not new XSim runs. A job never gets to train on its own seed.
"""
from common import *
from analysis import load_int, triple
from collections import defaultdict
from statistics import mean
import argparse

NAMES=('fifo','b','wc')
TYPES=('steady','abrupt','alternating')
REGIMES=tuple((p,m) for p in (10,20,35) for m in (4,5))

def features(row):
    # Never use the planned delay, injected probability, seed, or future work.
    # For WC charge its real two drain intervals as part of the observed write time.
    return row['read'],row['update']+row['drain']

def fit(train):
    table=defaultdict(list)
    for state,replay in train:
        table[state].append(replay)
    need(set(table)==set(REGIMES) and all(len(x)==2 for x in table.values()),'training records')
    profiles={}
    for kind in NAMES:
        for state in REGIMES:
            a,b=[features(sample[kind]) for sample in table[state]]
            profiles[kind,state]=tuple((x+y)/2 for x,y in zip(a,b))
    def decide(kind,other,last_read,last_write,remaining,return_home):
        def distance(state):
            x,y=profiles[kind,state]
            return abs(x-last_read)/x+abs(y-last_write)/y
        state=min(REGIMES,key=distance)
        data=table[state]
        gain=min(x[kind]['cycles']-x[other]['cycles'] for x in data)
        price=max(x['move']['to_B' if other=='b' else 'to_original'] for x in data)
        if return_home:price=max(x['move']['round_trip'] for x in data)
        return state,remaining*gain-price
    return decide

def observations(root):
    jobs=load_int(root/'paired/sessions.csv')
    costs={(r['prob'],r['mode'],r['seed']):r for r in load_int(root/'layout/migrations.csv')}
    training=[]
    withheld={}
    for tag,f,b,w in triple(jobs):
        k=(f['prob'],f['mode'])
        s=f['seed']
        need(f['n']==17 and w['partial_drains']==1,'fenced job')
        data=dict(fifo=f,b=b,wc=w,move=costs[(*k,s)])
        if s<20261225:training.append((k,data))
        else:withheld[k,s]=data
    need(len(withheld)==18,'missing holdout')
    return fit(training),withheld

def phases(pattern,initial,n):
    # The next regime is intentionally hidden from the selector.
    change=(45-initial[0] if initial[0]!=20 else 20,9-initial[1])
    if pattern=='steady':return [initial]*n
    if pattern=='abrupt':return [initial]*max(1,n//2)+[change]*(n-max(1,n//2))
    return [initial if j%2==0 else change for j in range(n)]

def cost(orig,dest,data):
    if orig==dest:return 0
    return data['move']['to_B' if dest=='b' else 'to_original']

def simulate(decide,history,states,start,alt,restore):
    # Require two consecutive indications of a gain. A move is charged
    # at the job boundary just observed, before the next job begins.
    current=start
    keep=selected=moved=correct=switches=streak=0
    predictions=0
    for i,(job,actual) in enumerate(zip(history,states)):
        keep+=job[start]['cycles']
        selected+=job[current]['cycles']
        remaining=len(history)-1-i
        if not remaining:break
        other=alt if current==start else start
        predicted,margin=decide(current,other,*features(job[current]),remaining,restore and current==start)
        predictions+=1
        correct+=int(predicted==actual)
        streak=streak+1 if margin>0 else 0
        if streak>=2:
            moved+=cost(current,other,job)
            current=other
            switches+=1
            streak=0
    if restore and current!=start:
        moved+=cost(current,start,history[-1])
        switches+=1
    # Offline lower bound over both layouts including all move charges.
    dp={start:0,alt:float('inf')}
    for i,job in enumerate(history):
        dp={x:acc+job[x]['cycles'] for x,acc in dp.items()}
        if i+1<len(history):
            dp={x:min(dp[y]+cost(y,x,job) for y in dp) for x in dp}
    best=min(dp[x]+(cost(x,start,history[-1]) if restore else 0) for x in dp)
    actual=selected+moved
    need(actual>=best and keep>=best and correct<=predictions,'inconsistent decision cost')
    return dict(predictions=predictions,correct=correct,switches=switches,move_cycles=moved,
                keep=keep,selected=actual,saved=keep-actual,optimal=best,regret=actual-best)

def scenarios(root):
    decide,data=observations(root)
    for pattern in TYPES:
        for n in ((1,5,20) if pattern=='steady' else (5,20)):
            for start,alt in (('fifo','b'),('wc','b'),('b','wc')):
                for restore in (0,1):
                    for initial,seed in sorted(data):
                        states=phases(pattern,initial,n)
                        need(all(k in REGIMES for k in states),'bad trace plan')
                        jobs=[data[k,seed] for k in states]
                        result=simulate(decide,jobs,states,start,alt,restore)
                        yield dict(pattern=pattern,tokens=n*17,start=start,alt=alt,restore=restore,
                                   prob=initial[0],mode=initial[1],seed=seed,**result)

def totals(records):
    groups=defaultdict(list)
    cols=('pattern','tokens','start','alt','restore')
    for r in records:groups[tuple(r[k] for k in cols)].append(r)
    for key,rows in groups.items():
        s=lambda name:sum(r[name] for r in rows)
        yield dict(**dict(zip(cols,key)),tests=len(rows),predictions=s('predictions'),correct=s('correct'),
          switches=s('switches'),improved=sum(x['saved']>0 for x in rows),slower=sum(x['saved']<0 for x in rows),
          keep=s('keep'),selected=s('selected'),saved=s('saved'),saved_pct=f"{100*s('saved')/s('keep'):.5f}",
          worst=min(r['saved'] for r in rows),regret=s('regret'))

def check(root,verify=True):
    rows=list(scenarios(root))
    sums=list(totals(rows))
    need(len(rows)==756 and len(sums)==42,'scenario counts')
    for x in rows:
        if x['tokens']==17:need(x['saved']==x['predictions']==x['switches']==0,'lookahead')
    report(root/'decisions.csv',rows,verify)
    report(root/'selector.csv',sums,verify)
    print(len(rows),'projections,',len(sums),'groups, held-out replay only')
    print(csv_text([x for x in sums if x['tokens']==340 and not x['restore']]))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder',type=Path,default=SAVED)
    parser.add_argument('--write',action='store_true')
    args=parser.parse_args()
    check(args.folder,not args.write)
