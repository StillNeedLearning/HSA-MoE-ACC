# Optional reference export. Run from the pinned OpenTPU Python environment.
import sys
from pathlib import Path
import numpy as np
from opentpu import fp32 as F

source, out = Path(sys.argv[1]), Path(sys.argv[2])
z = np.load(source, allow_pickle=False)
v, scale = F.quantize(z['v'])
with (out/'incoming.hex').open('w',encoding='ascii') as f:
    for beat in v.reshape(-1,16):
        print(beat.tobytes()[::-1].hex(),file=f)

# Query indices 4*h+l attend to KV head h. Keep the cache permutation in physical slot order.
# Each sample uses the same scale for all 256 coefficients, even when the MM is split.
with (out/'act.hex').open('w',encoding='ascii') as f:
    for t in (256,255,257,512):
        slots = t - ((t-np.arange(256)) % 256)
        for lane in range(-1,4):
            for h in range(4):
                if lane<0:
                    x=((np.arange(256)%128*7+3)%11-5).astype(np.int8)
                    s=np.float32(1)
                else:
                    q=z['q'][t,4*h+lane].astype(np.float64)
                    k=z['k'][slots,h].astype(np.float64)
                    score=(k@q)/np.sqrt(128.0)
                    p=np.exp(score-np.max(score))
                    p=p/p.sum()
                    x,s=F.quantize((p*scale[slots,h]).astype(np.float32))
                for start in (0,128):
                    print(np.float32(s).tobytes()[::-1].hex()+x[start:start+128].tobytes()[::-1].hex(),file=f)
