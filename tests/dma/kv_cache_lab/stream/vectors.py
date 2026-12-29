"""Independent reference: direct slot lookup and exact integer dot products."""
from common import *
from reference import f32,numbers,POSITIONS
from functools import lru_cache
import operator,struct

@lru_cache(None)
def inputs():
    act=read(HERE/'acts.hex').splitlines()
    need(len(act)==513*32 and all(len(a)==264 for a in act),'ACT shape')
    prev=read(LAB/'data/act.hex').splitlines()
    for i,t in enumerate(POSITIONS):
        need(act[32*t:32*t+32]==prev[40*i+8:40*i+40],'ACT compatibility')
    v=read(LAB/'data/incoming.hex').splitlines()
    need(len(v)==513*32,'V shape')
    vt=list(zip(*[numbers(''.join(v[i:i+32][::-1])) for i in range(0,len(v),32)]))
    return act,vt,prev

@lru_cache(None)
def reference(t,lane):
    act,vt,prev=inputs()
    if lane==-1:
        # Fixed coefficients for direct comparison to B9 at t=256.
        need(t in POSITIONS,'fixed vector index')
        start=40*POSITIONS.index(t)
        records=prev[start:start+8]
    else:
        start=t*32+lane*8
        records=act[start:start+8]
    gold=[]
    for h in range(4):
        a,b=records[h*2:h*2+2]
        need(a[:8]==b[:8],'ACT group scale')
        s=struct.unpack('>f',bytes.fromhex(a[:8]))[0]
        coeff=numbers(a[8:])+numbers(b[8:])
        part=[[],[],[]]
        for d in range(h*128,h*128+128):
            col=vt[d]
            if t<255: slots=col[:t+1]+(0,)*(255-t)
            else: slots=col[t-t%256:t+1]+col[t-255:t-t%256]
            need(len(slots)==256,'bad slots')
            lo=sum(map(operator.mul,coeff[:128],slots[:128]))
            hi=sum(map(operator.mul,coeff[128:],slots[128:]))
            part[0].append(f32(lo*s))
            part[1].append(f32(f32(lo*s)+f32(hi*s)))
            part[2].append(f32((lo+hi)*s))
        for vec in part:
            gold.extend(struct.pack('>f',x).hex() for x in vec)
    return '\n'.join(records)+'\n','\n'.join(gold)+'\n'

def make(work,t0,n,q,fixed):
    acts,gold=[],[]
    for t in range(t0,t0+n):
        for lane in range(q):
            a,b=reference(t,-1 if fixed else lane)
            acts.append(a)
            gold.append(b)
    (work/'act.hex').write_text(''.join(acts),encoding='ascii',newline='\n')
    (work/'gold.hex').write_text(''.join(gold),encoding='ascii',newline='\n')

def check():
    matches=''.join(reference(t,l)[1] for t in POSITIONS for l in range(-1,4))
    need(matches==read(LAB/'data/gold.hex'),'B9 golden mismatch')
    print('PASS: all 30720 legacy TMEM reference words reproduced.')
if __name__=='__main__': check()
