"""Build independent expected TMEM words and reproducible stall schedules with standard Python."""
import struct
import random
from pathlib import Path

POSITIONS = (256,255,257,512)
def f32(x):
    return struct.unpack('>f',struct.pack('>f',x))[0]

def numbers(line):
    return tuple(b if b<128 else b-256 for b in bytes.fromhex(line)[::-1])

def expected(folder):
    v = [numbers(x) for x in (folder/'incoming.hex').read_text().splitlines()]
    acts = (folder/'act.hex').read_text().splitlines()
    if len(v)!=513*32 or len(acts)!=160:
        raise ValueError('vector size')
    # [sample][KV head][first partial, split final, unsplit final][dimension]
    for n,t in enumerate(POSITIONS):
        slots = [t-((t-i)%256) for i in range(256)]
        for lane in range(5):
            for h in range(4):
                rec = acts[(n*5+lane)*8+h*2:(n*5+lane)*8+h*2+2]
                assert rec[0][:8]==rec[1][:8]
                s=struct.unpack('>f',bytes.fromhex(rec[0][:8]))[0]
                vec=numbers(rec[0][8:])+numbers(rec[1][8:])
                p=[[],[],[]]
                for d in range(128):
                    products=[vec[i]*v[tok*32+h*8+d//16][d%16] for i,tok in enumerate(slots)]
                    lo,hi=f32(sum(products[:128])*s),f32(sum(products[128:])*s)
                    p[0].append(lo)
                    p[1].append(f32(lo+hi))
                    p[2].append(f32(sum(products)*s))
                for arr in p:
                    for y in arr:
                        yield struct.pack('>f',y).hex()

def record(rng,prob):
    if prob==20:
        return sum((rng.randrange(5)!=0)<<k for k in range(6))
    return sum((rng.randrange(100)>=prob)<<k for k in range(6))

def pauses(seed=20261223,prob=20):
    rng=random.Random(seed)
    for i in range(32768):
        yield '%02x'%record(rng,prob)
def save(path,lines):
    path.write_text(''.join(row+'\n' for row in lines),encoding='ascii')
if __name__=='__main__':
    import sys
    folder=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parent/'data'
    save(folder/'gold.hex',expected(folder))
    save(folder/'pause.hex',pauses())
